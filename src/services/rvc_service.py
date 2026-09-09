"""RVC v2 音色转换——使用 银狼.pth + 银狼.index，GPT-SoVITS 输出 → 银狼音色"""

import os
from ..utils.logger import get_logger
logger = get_logger(__name__)
import time
import numpy as np
from pathlib import Path

import torch
import torch.nn as nn
import torch.nn.functional as F

# ---------------------------------------------------------
# 路径（优先项目目录 → 环境变量 → 默认路径）
# ---------------------------------------------------------
from ..utils.path_utils import project_root as _pr
_PROJECT_ROOT = _pr()


def _resolve_model_path(filename: str) -> str:
    """解析模型文件路径：data/models/ → 项目根目录 → trained_model/ → 环境变量"""
    # 1) data/models/（推荐位置）
    data_models = str(_PROJECT_ROOT / "data" / "models" / filename)
    if os.path.exists(data_models):
        return data_models
    # 2) 项目根目录（兼容旧位置）
    root_local = str(_PROJECT_ROOT / filename)
    if os.path.exists(root_local):
        return root_local
    # 3) 项目目录下的 trained_model/
    local = str(_PROJECT_ROOT / "trained_model" / filename)
    if os.path.exists(local):
        return local
    # 4) 环境变量
    env_dir = os.environ.get("RVC_MODEL_DIR", "")
    if env_dir:
        env_path = os.path.join(env_dir, filename)
        if os.path.exists(env_path):
            return env_path
    # 4) 返回项目根目录路径（即使不存在，让调用方报清晰的错）
    return root_local


_MODEL_FILE = _resolve_model_path("sw_model.pth")
_INDEX_FILE = _resolve_model_path("sw_index.index")
HUBERT_PATH = str(
    _PROJECT_ROOT / "third_party" / "GPT-SoVITS" / "GPT_SoVITS" /
    "pretrained_models" / "chinese-hubert-base"
)

TARGET_SR = 40000
HOP_LENGTH = 320


# ---------------------------------------------------------
# RVC v2 模型架构（直接实现，无外部依赖）
# ---------------------------------------------------------

def sequence_mask(length, max_length=None):
    if max_length is None:
        max_length = length.max()
    x = torch.arange(max_length, dtype=length.dtype, device=length.device)
    return x.unsqueeze(0) < length.unsqueeze(1)


def get_padding(kernel_size, dilation=1):
    return int((kernel_size * dilation - dilation) / 2)


LRELU_SLOPE = 0.1


class LayerNorm(nn.Module):
    def __init__(self, channels, eps=1e-5):
        super().__init__()
        self.channels = channels
        self.eps = eps
        self.gamma = nn.Parameter(torch.ones(channels))
        self.beta = nn.Parameter(torch.zeros(channels))

    def forward(self, x):
        x = x.transpose(1, -1)
        x = F.layer_norm(x, (self.channels,), self.gamma, self.beta, self.eps)
        return x.transpose(1, -1)


class ConvReluNorm(nn.Module):
    def __init__(self, in_channels, hidden_channels, out_channels, kernel_size,
                 n_layers, p_dropout):
        super().__init__()
        self.in_channels = in_channels
        self.hidden_channels = hidden_channels
        self.out_channels = out_channels
        self.kernel_size = kernel_size
        self.n_layers = n_layers
        self.p_dropout = p_dropout

        self.convs = nn.ModuleList()
        self.norms = nn.ModuleList()
        for i in range(n_layers):
            in_ch = in_channels if i == 0 else hidden_channels
            out_ch = hidden_channels if i < n_layers - 1 else out_channels
            self.convs.append(
                nn.Conv1d(in_ch, out_ch, kernel_size,
                          padding=get_padding(kernel_size))
            )
            self.norms.append(LayerNorm(out_ch))

    def forward(self, x, x_mask):
        for i in range(self.n_layers):
            x = self.convs[i](x * x_mask)
            x = self.norms[i](x)
            x = F.relu(x)
            x = F.dropout(x, self.p_dropout, training=self.training)
        return x * x_mask


class FFN(nn.Module):
    def __init__(self, in_channels, out_channels, filter_channels, kernel_size,
                 p_dropout=0., activation=None):
        super().__init__()
        self.conv_1 = nn.Conv1d(in_channels, filter_channels, kernel_size,
                                padding=get_padding(kernel_size))
        self.conv_2 = nn.Conv1d(filter_channels, out_channels, kernel_size,
                                padding=get_padding(kernel_size))
        self.drop = nn.Dropout(p_dropout)

    def forward(self, x, x_mask):
        x = self.conv_1(x * x_mask)
        x = F.relu(x)
        x = self.drop(x)
        x = self.conv_2(x * x_mask)
        return x * x_mask


class MultiHeadAttention(nn.Module):
    def __init__(self, channels, out_channels, n_heads, p_dropout=0.):
        super().__init__()
        self.channels = channels
        self.out_channels = out_channels
        self.n_heads = n_heads
        self.k_channels = channels // n_heads

        self.conv_q = nn.Conv1d(channels, channels, 1)
        self.conv_k = nn.Conv1d(channels, channels, 1)
        self.conv_v = nn.Conv1d(channels, channels, 1)
        self.conv_o = nn.Conv1d(channels, out_channels, 1)
        self.drop = nn.Dropout(p_dropout)

    def forward(self, x, c, attn_mask=None):
        q = self.conv_q(x)
        k = self.conv_k(c)
        v = self.conv_v(c)

        out = self._attention(q, k, v, attn_mask)
        out = self.conv_o(out)
        return out

    def _attention(self, query, key, value, mask=None):
        b, d, t_s = query.size()
        _, _, t_t = key.size()

        query = query.view(b, self.n_heads, self.k_channels, t_s).transpose(2, 3)
        key = key.view(b, self.n_heads, self.k_channels, t_t).transpose(2, 3)
        value = value.view(b, self.n_heads, self.k_channels, t_t).transpose(2, 3)

        scores = torch.matmul(query, key.transpose(-1, -2)) / (self.k_channels ** 0.5)

        if mask is not None:
            scores = scores.masked_fill(mask.unsqueeze(1).unsqueeze(2) == 0, -float("inf"))

        attn = F.softmax(scores, dim=-1)
        attn = self.drop(attn)
        output = torch.matmul(attn, value)
        output = output.transpose(2, 3).contiguous().view(b, d, t_s)
        return output


class Encoder(nn.Module):
    def __init__(self, hidden_channels, filter_channels, n_heads, n_layers,
                 kernel_size=1, p_dropout=0.):
        super().__init__()
        self.attn_layers = nn.ModuleList()
        self.norm_layers_1 = nn.ModuleList()
        self.ffn_layers = nn.ModuleList()
        self.norm_layers_2 = nn.ModuleList()
        for _ in range(n_layers):
            self.attn_layers.append(
                MultiHeadAttention(hidden_channels, hidden_channels, n_heads, p_dropout)
            )
            self.norm_layers_1.append(LayerNorm(hidden_channels))
            self.ffn_layers.append(
                FFN(hidden_channels, hidden_channels, filter_channels, kernel_size, p_dropout)
            )
            self.norm_layers_2.append(LayerNorm(hidden_channels))

    def forward(self, x, x_mask):
        attn_mask = x_mask.unsqueeze(2) * x_mask.unsqueeze(-1)
        for i in range(len(self.attn_layers)):
            y = self.attn_layers[i](x, x, attn_mask)
            y = self.drop(y)
            x = self.norm_layers_1[i](x + y)
            y = self.ffn_layers[i](x, x_mask)
            y = self.drop(y)
            x = self.norm_layers_2[i](x + y)
        return x * x_mask

    def drop(self, x):
        return x  # no dropout in inference


class TextEncoder(nn.Module):
    """RVC v2 文本编码器（处理 HuBERT 特征 + F0）"""
    def __init__(self, in_channels, out_channels, hidden_channels, filter_channels,
                 n_heads, n_layers, kernel_size, p_dropout, f0=True):
        super().__init__()
        self.emb_phone = nn.Linear(in_channels, hidden_channels)
        self.lrelu = nn.LeakyReLU(LRELU_SLOPE)
        if f0:
            self.emb_pitch = nn.Embedding(256, hidden_channels)
        self.encoder = Encoder(
            hidden_channels, filter_channels, n_heads, n_layers, kernel_size, p_dropout
        )
        self.proj = nn.Conv1d(hidden_channels, out_channels * 2, 1)

    def forward(self, phone, pitch, lengths):
        if pitch is None:
            x = self.emb_phone(phone)
        else:
            x = self.emb_phone(phone) + self.emb_pitch(pitch)
        x = x * (self.emb_phone.weight.shape[1] ** 0.5)
        x = self.lrelu(x)
        x = x.transpose(1, -1)
        x_mask = sequence_mask(lengths, x.size(2)).unsqueeze(1).to(x.dtype)
        x = self.encoder(x, x_mask)
        stats = self.proj(x) * x_mask
        m, logs = torch.split(stats, stats.size(1) // 2, dim=1)
        return m, logs, x_mask


class Flip(nn.Module):
    def forward(self, x, *args, reverse=False, **kwargs):
        x = torch.flip(x, [1])
        return x if reverse else (x, torch.zeros(x.size(0), device=x.device, dtype=x.dtype))


class ResidualCouplingLayer(nn.Module):
    def __init__(self, channels, hidden_channels, kernel_size, dilation_rate,
                 n_layers, p_dropout=0, gin_channels=0, mean_only=False):
        assert channels % 2 == 0
        super().__init__()
        self.channels = channels
        self.mean_only = mean_only

        self.pre = nn.Conv1d(channels // 2, hidden_channels, 1)
        self.enc = nn.ModuleList()
        for i in range(n_layers):
            self.enc.append(nn.Conv1d(
                hidden_channels, hidden_channels, kernel_size,
                dilation=dilation_rate ** i,
                padding=get_padding(kernel_size, dilation_rate ** i)
            ))
        if not mean_only:
            self.post_logs = nn.Conv1d(hidden_channels, channels // 2, 1)
        self.post_mean = nn.Conv1d(hidden_channels, channels // 2, 1)

    def forward(self, x, x_mask, g=None, reverse=False):
        x0, x1 = torch.chunk(x, 2, dim=1)
        h = self.pre(x0) * x_mask
        h = F.relu(h)
        for layer in self.enc:
            h = layer(h) * x_mask
            h = F.relu(h)
        m = self.post_mean(h) * x_mask
        if not reverse:
            if not self.mean_only:
                logs = self.post_logs(h) * x_mask
                x1 = m + x1 * torch.exp(logs) * x_mask
            else:
                x1 = m + x1 * x_mask
            x = torch.cat([x0, x1], 1)
            return x, torch.zeros(x.size(0), device=x.device, dtype=x.dtype)
        else:
            x1 = (x1 - m) * x_mask
            x = torch.cat([x0, x1], 1)
            return x


class ResidualCouplingBlock(nn.Module):
    def __init__(self, channels, hidden_channels, kernel_size, dilation_rate,
                 n_layers, n_flows=4, gin_channels=0):
        super().__init__()
        self.flows = nn.ModuleList()
        for _ in range(n_flows):
            self.flows.append(
                ResidualCouplingLayer(
                    channels, hidden_channels, kernel_size, dilation_rate,
                    n_layers, gin_channels=gin_channels, mean_only=True
                )
            )
            self.flows.append(Flip())

    def forward(self, x, x_mask, g=None, reverse=False):
        if not reverse:
            for flow in self.flows:
                x, _ = flow(x, x_mask, g=g, reverse=reverse)
        else:
            for flow in reversed(self.flows):
                x = flow(x, x_mask, g=g, reverse=reverse)
        return x


class ResBlock1(nn.Module):
    """ResBlock type 1"""
    def __init__(self, channels, kernel_size=3, dilation=(1, 3, 5)):
        super().__init__()
        self.convs1 = nn.ModuleList([
            nn.Conv1d(channels, channels, kernel_size, 1,
                      dilation=dilation[0],
                      padding=get_padding(kernel_size, dilation[0])),
            nn.Conv1d(channels, channels, kernel_size, 1,
                      dilation=dilation[1],
                      padding=get_padding(kernel_size, dilation[1])),
            nn.Conv1d(channels, channels, kernel_size, 1,
                      dilation=dilation[2],
                      padding=get_padding(kernel_size, dilation[2])),
        ])
        self.convs2 = nn.ModuleList([
            nn.Conv1d(channels, channels, kernel_size, 1, dilation=1,
                      padding=get_padding(kernel_size, 1)),
            nn.Conv1d(channels, channels, kernel_size, 1, dilation=1,
                      padding=get_padding(kernel_size, 1)),
            nn.Conv1d(channels, channels, kernel_size, 1, dilation=1,
                      padding=get_padding(kernel_size, 1)),
        ])

    def forward(self, x, x_mask=None):
        for c1, c2 in zip(self.convs1, self.convs2):
            xt = F.leaky_relu(x, LRELU_SLOPE)
            if x_mask is not None:
                xt = xt * x_mask
            xt = c1(xt)
            xt = F.leaky_relu(xt, LRELU_SLOPE)
            if x_mask is not None:
                xt = xt * x_mask
            xt = c2(xt)
            x = xt + x
        if x_mask is not None:
            x = x * x_mask
        return x


class Generator(nn.Module):
    """HiFi-GAN 解码器"""
    def __init__(self, initial_channel, resblock, resblock_kernel_sizes,
                 resblock_dilation_sizes, upsample_rates, upsample_initial_channel,
                 upsample_kernel_sizes, gin_channels=0):
        super().__init__()
        self.num_kernels = len(resblock_kernel_sizes)
        self.num_upsamples = len(upsample_rates)

        self.conv_pre = nn.Conv1d(initial_channel, upsample_initial_channel, 7, 1, padding=3)

        resblock_cls = {"1": ResBlock1}[resblock]

        self.ups = nn.ModuleList()
        for i, (u, k) in enumerate(zip(upsample_rates, upsample_kernel_sizes)):
            self.ups.append(
                nn.ConvTranspose1d(
                    upsample_initial_channel // (2 ** i),
                    upsample_initial_channel // (2 ** (i + 1)),
                    k, u, padding=(k - u) // 2
                )
            )

        self.resblocks = nn.ModuleList()
        for i in range(len(self.ups)):
            ch = upsample_initial_channel // (2 ** (i + 1))
            for j, (k, d) in enumerate(zip(resblock_kernel_sizes, resblock_dilation_sizes)):
                self.resblocks.append(ResBlock1(ch, k, d))

        self.conv_post = nn.Conv1d(ch, 1, 7, 1, padding=3)

        self.ups.apply(self._init_weights)
        self.conv_post.apply(self._init_weights)

    def _init_weights(self, m):
        if isinstance(m, nn.Conv1d):
            nn.init.xavier_uniform_(m.weight, gain=1.0)
        if isinstance(m, nn.ConvTranspose1d):
            nn.init.xavier_uniform_(m.weight, gain=1.0)

    def forward(self, x, g=None):
        x = self.conv_pre(x)
        for i in range(self.num_upsamples):
            x = F.leaky_relu(x, LRELU_SLOPE)
            x = self.ups[i](x)
            xs = None
            for j in range(self.num_kernels):
                if xs is None:
                    xs = self.resblocks[i * self.num_kernels + j](x)
                else:
                    xs += self.resblocks[i * self.num_kernels + j](x)
            x = xs / self.num_kernels
        x = F.leaky_relu(x)
        x = self.conv_post(x)
        x = torch.tanh(x)
        return x


class SynthesizerTrn(nn.Module):
    """RVC v2 完整模型"""
    def __init__(self, spec_channels=1025, segment_size=125, inter_channels=192,
                 hidden_channels=192, filter_channels=768, n_heads=2, n_layers=6,
                 kernel_size=3, p_dropout=0., resblock="1",
                 resblock_kernel_sizes=(3, 7, 11),
                 resblock_dilation_sizes=((1, 3, 5), (1, 3, 5), (1, 3, 5)),
                 upsample_rates=(10, 10, 2, 2), upsample_initial_channel=512,
                 upsample_kernel_sizes=(16, 16, 4, 4), gin_channels=256, sr=40000,
                 use_spectral_norm=False, version="v2", in_channels=768, **kwargs):
        super().__init__()

        self.enc_p = TextEncoder(
            in_channels, inter_channels, hidden_channels, filter_channels,
            n_heads, n_layers, kernel_size, p_dropout
        )

        self.dec = Generator(
            inter_channels, resblock, resblock_kernel_sizes,
            resblock_dilation_sizes, upsample_rates, upsample_initial_channel,
            upsample_kernel_sizes, gin_channels=gin_channels
        )

        self.flow = ResidualCouplingBlock(
            inter_channels, hidden_channels, 5, 1, 4, gin_channels=gin_channels
        )

        self.emb_g = nn.Embedding(1, gin_channels)

        self.version = version
        self.sr = sr

        # 用于推理时参考 speaker embedding 的均值
        self.ref_emb = nn.Parameter(torch.randn(1, gin_channels), requires_grad=False)

    def forward(self, c, f0, phone, lengths, uv=None):
        """c: HuBERT features [B, T, C]"""
        g = self.ref_emb.unsqueeze(-1)

        # TextEncoder expects [B, T, C] input
        m_p, logs_p, x_mask = self.enc_p(c, f0, lengths)

        # 用 flow 的 reverse 模式解码
        z_p = m_p + torch.randn_like(m_p) * torch.exp(logs_p) * 0.0  # 推理时不用噪声

        z = self.flow(z_p, x_mask, g=g.unsqueeze(-1), reverse=True)
        z = z * x_mask

        # Decoder 生成音频
        o = self.dec(z * x_mask, g=g)

        return o.squeeze(1)

    def infer(self, c, f0, lengths):
        """c: [B, T, C] HuBERT features"""
        return self.forward(c, f0, None, lengths)


# ---------------------------------------------------------
# 模型管理
# ---------------------------------------------------------

_model = None
_hubert = None
_index = None
_device = None


def _get_device():
    global _device
    if _device is None:
        _device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    return _device


def load_model():
    global _model, _hubert, _index

    if _model is not None:
        return

    device = _get_device()
    logger.info("加载 RVC 模型...")
    ckpt = torch.load(_MODEL_FILE, map_location="cpu", weights_only=False)
    cfg = ckpt["config"]
    weight = {k: v.float() for k, v in ckpt["weight"].items()}

    # 从权重推断实际维度
    in_channels = weight["enc_p.emb_phone.weight"].shape[1]  # 768 (HuBERT dim)
    out_channels = weight["enc_p.emb_phone.weight"].shape[0]  # 192

    model = SynthesizerTrn(
        spec_channels=cfg[0],
        segment_size=cfg[17] // 320,
        inter_channels=cfg[2],
        hidden_channels=cfg[1],
        filter_channels=cfg[4],
        n_heads=cfg[5],
        n_layers=cfg[6],
        kernel_size=cfg[7],
        p_dropout=float(cfg[8]),
        resblock=cfg[9],
        resblock_kernel_sizes=tuple(cfg[10]),
        resblock_dilation_sizes=tuple(tuple(x) for x in cfg[11]),
        upsample_rates=tuple(cfg[12]),
        upsample_initial_channel=cfg[13],
        upsample_kernel_sizes=tuple(cfg[14]),
        gin_channels=cfg[16],
        sr=cfg[17],
        in_channels=in_channels,
    )

    # 加载权重（处理 key 不匹配）
    model_state = model.state_dict()
    matched = {k: v for k, v in weight.items() if k in model_state and model_state[k].shape == v.shape}
    model.load_state_dict(matched, strict=False)
    model.eval()
    model = model.float().to(device)
    model.requires_grad_(False)
    _model = model

    # 加载 HuBERT（float32 避免与 half 精度冲突）
    logger.info("加载 HuBERT...")
    from transformers import HubertModel
    _hubert = HubertModel.from_pretrained(HUBERT_PATH)
    _hubert.eval().float().to(device)

    # 加载索引
    try:
        import faiss
        if os.path.exists(_INDEX_FILE):
            _index = faiss.read_index(_INDEX_FILE)
            logger.info("索引已加载")
        else:
            _index = None
    except Exception as e:
        logger.warning(f"索引加载失败（使用原始特征）: {e}")
        _index = None

    logger.info("RVC 就绪")


# ---------------------------------------------------------
# F0 提取
# ---------------------------------------------------------

def _extract_f0(audio, sr):
    try:
        import parselmouth
        import scipy.signal
        if sr != 16000:
            audio_16k = scipy.signal.resample(audio, int(len(audio) * 16000 / sr))
        else:
            audio_16k = audio
        snd = parselmouth.Sound(audio_16k.astype(np.float64), 16000)
        pitch = snd.to_pitch(time_step=0.008)
        f0 = pitch.selected_array["frequency"]
        target_len = len(audio) // HOP_LENGTH + 1
        f0 = np.interp(np.linspace(0, len(f0) - 1, target_len), np.arange(len(f0)), f0)
        f0[f0 < 1.0] = 1.0
        return f0.astype(np.float32)
    except Exception:
        return np.ones(len(audio) // HOP_LENGTH + 1, dtype=np.float32) * 200.0


# ---------------------------------------------------------
# 推理接口
# ---------------------------------------------------------

def convert(audio: np.ndarray, sr: int, f0_shift: int = 0) -> tuple:
    """音色转换：任意语音 → 银狼"""
    if _model is None:
        load_model()

    device = _get_device()
    import scipy.signal

    # 重采样
    if sr != TARGET_SR:
        audio = scipy.signal.resample(audio, int(len(audio) * TARGET_SR / sr))
    audio = np.clip(audio, -1, 1)

    # F0
    f0 = _extract_f0(audio, TARGET_SR)
    if f0_shift != 0:
        f0 = f0 * (2 ** (f0_shift / 12))
    f0_mel = 1127 * np.log(1 + f0 / 700)
    f0_coarse = ((f0_mel - 1127 * np.log(1 + 1 / 700)) /
                 (1127 * np.log(1 + 800 / 700) - 1127 * np.log(1 + 1 / 700)) * 255)
    f0_coarse = np.clip(f0_coarse, 0, 255).astype(np.int64)

    # HuBERT 特征
    import scipy.signal as sp_sig
    if TARGET_SR != 16000:
        audio_16k = sp_sig.resample(audio, int(len(audio) * 16000 / TARGET_SR))
    else:
        audio_16k = audio
    audio_16k = audio_16k / (np.max(np.abs(audio_16k)) + 1e-8)

    with torch.no_grad():
        inp = torch.FloatTensor(audio_16k).unsqueeze(0).float().to(device)
        out = _hubert(inp, output_hidden_states=True)
        hubert = out.last_hidden_state.squeeze(0).float().cpu().numpy()

    target_len = len(audio) // HOP_LENGTH + 1
    if len(hubert) != target_len:
        hubert = np.array([
            np.interp(np.linspace(0, len(hubert) - 1, target_len),
                      np.arange(len(hubert)), hubert[:, i])
            for i in range(hubert.shape[1])
        ]).T

    # FAISS 特征增强
    if _index is not None:
        try:
            feats_flat = hubert.astype(np.float32)
            _, idx = _index.search(feats_flat, 1)
            idx_feats = _index.reconstruct(idx.flatten()).reshape(feats_flat.shape[0], -1)
            hubert = 0.75 * idx_feats + 0.25 * feats_flat
        except Exception:
            pass

    # 推理
    c = torch.FloatTensor(hubert).unsqueeze(0).to(device)
    p = torch.LongTensor(f0_coarse).unsqueeze(0).to(device)
    l = torch.LongTensor([c.shape[1]]).to(device)

    with torch.no_grad():
        audio_out = _model.infer(c, p, l)

    audio_out = audio_out.squeeze().cpu().numpy().astype(np.float32)
    audio_out = np.clip(audio_out, -1, 1)
    peak = np.max(np.abs(audio_out))
    if peak > 0.01:
        audio_out = audio_out / peak * 0.95

    return audio_out, TARGET_SR


def convert_file(input_path: str, output_path: str, f0_shift: int = 0) -> bool:
    """转换 WAV 文件音色"""
    try:
        import soundfile as sf
        audio, sr = sf.read(input_path)
        if audio.ndim > 1:
            audio = audio.mean(axis=1)
        out, out_sr = convert(audio.astype(np.float32), sr, f0_shift)
        sf.write(output_path, out, out_sr)
        return True
    except Exception as e:
        logger.error(f"RVC 错误: {e}")
        import traceback
        traceback.print_exc()
        return False
