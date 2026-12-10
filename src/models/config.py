"""配置管理模型"""

import json
import os
import sys
import base64
from typing import Dict, Any, List
from dataclasses import dataclass, field
from copy import deepcopy

# API 密钥加密（Windows 用 DPAPI，绑定当前用户账户，无明文密钥文件）
ENABLE_ENCRYPTION = True

# 思考模式分场景策略 —— "auto" 时按场景查这张表。
# 依据（2026-10 实测，deepseek-v4-pro）：
#   思考开 first_char=3.42s / 关=0.69s；GAME-1000 预算被 reasoning 吃掉 111-317 token；
#   COMPACT-200 预算下 reasoning 274 字符、正文只剩 21 字符。
# 原则：**短回复场景一律关**（预算会被思维链吃掉，且这些调用不是用户主对话）；
#       **主对话不动**（当前线上就是思考开 high，改了会改人设表现）。
#
# extract（2026-10-26 真机实测后新增）：客观结构化抽取单独成场景，**必须开思考**。
#   起因：提醒功能上线后真机 0 命中，逐层隔离到 scene="compact"（思考被关）——
#   同一个 prompt、同一个 system，关思考 0/3，开思考 3/3，连续两轮复现。
#   probe20 的 2×2（10 个提醒说法 × 2 次 / 6 个事实 × 2 次，deepseek-v4-pro）：
#     提醒  人格+关思考 4/20 ｜ 人格+开思考 19/20 ｜ 抽取器+关思考 17/20 ｜ 抽取器+开思考 18/20
#     事实  人格+关思考 8/12 ｜ 人格+开思考 12/12 ｜ 抽取器+关思考 10/12 ｜ 抽取器+开思考 12/12
#   即：**换 system 文案只能缓解，不能替代思考**；关思考时模型常直接吐空
#   （tokens=1），这是静默失效 —— 不报错、不重试、主人永远等不到那句话。
#   与 compact 的区别不是 token 预算（抽取给足 800），而是「这类调用要的是准确，
#   不是快」：它跑在回复之后的后台，延迟不进主人的体感。
THINKING_POLICY = {
    "compact": "disabled",   # 内心独白/压缩，200 token
    "extract": "enabled",    # 客观结构化抽取（提醒/事实/记忆编辑/判重/摘要）
    "call": "disabled",      # 通话模式，2000 token，首字延迟决定体感
    "game": "disabled",      # 游戏模式，1000 token，要抢在玩家下个动作前说完
    "base": "enabled",       # 主对话，保持现状
    "deep": "enabled",       # 深度对话
    "test": "disabled",      # 连通性自检：5 token 预算下思考会吃光正文
}

# 思考强度分档（P2-5）。
# 只在**思考开着**的场景有意义，否则整张表都是空转。
# 依据：`reasoning_effort` 越高越费 token 也越慢，主对话用 high 已与线上现状一致，
# 深度对话才值得上 max；关思考的场景写 low 只是为了让表完整、不制造"缺失键"歧义。
THINKING_EFFORT_BY_SCENE = {
    "compact": "low",
    "extract": "low",        # 抽取要准不要慢，low 在 probe20 已到 18/20、12/12
    "call": "low",
    "game": "low",
    "base": "high",
    "deep": "max",
    "test": "low",
}

# 各家合法档位：Claude 的 output_config.effort 支持五档，
# DeepSeek 的 reasoning_effort 只认 low/high/max（其余会被映射，如 medium→high）。
_CLAUDE_EFFORTS = ("low", "medium", "high", "xhigh", "max")

# 已下线 / 已废弃的模型名 → 现行替代。
# 为什么要迁移而不是只改默认值：默认值只管**全新安装**，老机器读的是盘上那个值，
# 一辈子碰不到新默认值。而 `gpt-3.5-turbo` 的官方关停日是 2026-10-23、
# `claude-sonnet-4-20250514` 已不在 anthropic 1.x 的模型清单里 ——
# 这类"盘上写着坟场名，代码默认值却是好的"是最难自查的一种落后。
_RETIRED_MODELS = {
    "claude": {
        "claude-3-5-sonnet-20241022": "claude-sonnet-5-5",
        "claude-3-5-sonnet-latest": "claude-sonnet-5-5",
        "claude-3-5-haiku-20241022": "claude-haiku-4-5",
        "claude-sonnet-4-20250514": "claude-sonnet-5-5",
        "claude-opus-4-20250514": "claude-opus-5-5",
    },
    "openai": {
        "gpt-3.5-turbo": "gpt-5.5",
        "gpt-3.5-turbo-16k": "gpt-5.5",
        "gpt-4": "gpt-5.5",
        "gpt-4-turbo": "gpt-5.5",
        "gpt-4o": "gpt-5.5",
        "gpt-4o-mini": "gpt-5.4-mini",
    },
    "deepseek": {
        "deepseek-chat": "deepseek-v4-pro",
        "deepseek-reasoner": "deepseek-v4-pro",
        # 视觉别名：这两个旧名已下线，现行视觉模型只有 flash
        "deepseek-v4-flash": "deepseek-flash",
        "deepseek-v4-flash-vision-exp": "deepseek-flash",
    },
}


def _migrate_retired_models(data: Dict[str, Any]) -> tuple:
    """把 settings.json 里已下线的模型名换成现行名。

    返回 (新 dict, 是否有改动)。**逐字段处理**，不认识的名字原样保留 ——
    用户可能填的是第三方兼容端点的私有模型名，不能一刀切。
    """
    api = data.get("api")
    if not isinstance(api, dict):
        return data, False

    changed = False
    for provider, mapping in _RETIRED_MODELS.items():
        key = f"{provider}_model"
        cur = api.get(key)
        if isinstance(cur, str) and cur in mapping:
            api[key] = mapping[cur]
            changed = True

    return data, changed


# 环境变量优先读取的 API 密钥
_ENV_API_KEYS = {
    "claude": ("ANTHROPIC_API_KEY", "CLAUDE_API_KEY"),
    "openai": ("OPENAI_API_KEY",),
    "deepseek": ("DEEPSEEK_API_KEY",),
}


def _str_map(raw) -> Dict[str, str]:
    """只收 {str: str}，别的形状（手改坏的 json / null / 列表 / 嵌套字典）一律当空

    ⚠️ **这里不许抛异常**。`_load_config` 的 except 会把**整份**配置换成
    `AppConfig()`，里面含用户 DPAPI 加密的密钥密文；紧接着任何一次 `set()` 都会把
    settings.json 覆盖成默认值 —— 密钥就真没了。所以坏一格只坏一格。

    顺带收敛一类事故：key 里带点号时 `ConfigManager.set` 会把它写成嵌套字典
    （`ui.pet_outfits.凯.尔希` → `{"凯": {"尔希": ...}}`）—— 值不是 str 的条目
    直接丢弃，不往下传。
    """
    if not isinstance(raw, dict):
        return {}
    return {str(k): str(v) for k, v in raw.items() if isinstance(v, str)}


if sys.platform == "win32":
    import ctypes
    import ctypes.wintypes

    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", ctypes.wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_char)),
        ]

    def _dpapi_protect(plaintext: bytes) -> bytes:
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        buf = ctypes.create_string_buffer(plaintext, len(plaintext))
        in_blob = _DATA_BLOB(len(plaintext), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        out_blob = _DATA_BLOB()
        if not crypt32.CryptProtectData(
            ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)
        ):
            raise OSError("CryptProtectData 失败")
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            kernel32.LocalFree(out_blob.pbData)

    def _dpapi_unprotect(ciphertext: bytes) -> bytes:
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        buf = ctypes.create_string_buffer(ciphertext, len(ciphertext))
        in_blob = _DATA_BLOB(len(ciphertext), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        out_blob = _DATA_BLOB()
        if not crypt32.CryptUnprotectData(
            ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)
        ):
            raise OSError("CryptUnprotectData 失败")
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            kernel32.LocalFree(out_blob.pbData)
else:
    def _dpapi_protect(plaintext: bytes) -> bytes:
        raise OSError("DPAPI 仅支持 Windows")

    def _dpapi_unprotect(ciphertext: bytes) -> bytes:
        raise OSError("DPAPI 仅支持 Windows")


def _as_bridge_rows(value: Any) -> Any:
    """原样保留 `qq_bridges` 的每一项（只把 dict 复制一份）。

    刻意**不按类型过滤**：`to_dict → from_dict` 必须逐项保真，否则"配置里
    有一条读不认识的东西"会在下一次 `set()` 任何别的键时被静默抹掉 ——
    这正是 `test_config_roundtrip_covers_every_field` 守着的那件事。
    """
    if not isinstance(value, list):
        return value
    return [dict(item) if isinstance(item, dict) else item for item in value]


@dataclass
class AppConfig:
    """应用配置"""

    # API配置
    claude_api_key: str = ""
    openai_api_key: str = ""
    deepseek_api_key: str = ""
    default_provider: str = "claude"
    claude_model: str = "claude-sonnet-5-5"
    openai_model: str = "gpt-5.5"
    deepseek_model: str = "deepseek-v4-pro"  # DeepSeek V4 Pro
    # 视觉走 flash：v4-pro 不支持图像理解，实测传图返回空 content。
    # 与对话模型解耦——否则"为了看图把对话模型换成 flash"会连带改变人设表现。
    deepseek_vision_model: str = "deepseek-flash"

    # 思考模式策略："auto" 按场景分档（见 THINKING_POLICY），"enabled"/"disabled" 强制。
    # DeepSeek 思考模式默认开启且 effort=high，实测首字延迟 3.42s vs 关闭时 0.69s。
    thinking_mode: str = "auto"
    # 思考强度（仅 enabled 时下发）：minimal/low/medium/high/max
    thinking_effort: str = "high"
    # 自定义端点（第三方兼容服务/本地 vLLM）；空串 = 用官方端点
    claude_base_url: str = ""
    openai_base_url: str = ""
    deepseek_base_url: str = ""

    # 聊天配置
    default_persona: str = "普瑞赛斯"
    max_history: int = 200
    auto_scroll: bool = True
    show_timestamps: bool = True
    typing_effect: bool = True
    game_mode_enabled: bool = True
    game_mode_hotkey: str = "Ctrl+G"
    game_name: str = "三角洲行动（烽火模式）"

    # UI配置
    theme: str = "dark"
    # 13 = DESIGN_BASE_PX(设计稿基准)。**不是随手取的一个数**: 字号出口按
    # base/DESIGN_BASE_PX 缩放, 默认值与基准不一致 ⇒ 全新安装一直渲成 12/13=92%
    # 的设计稿, 而界面上没有任何地方看得出这件事。P6 收口时对齐。
    font_size: int = 13
    window_width: int = 1200
    window_height: int = 800
    language: str = "zh-CN"
    # 桌宠换装：{角色名: 换装 key}。key 的取值域见 DesktopOverlay.PERSONA_OUTFITS；
    # 只记"被显式选过"的角色，缺省 {} ⇒ 每个角色都走它自己的默认档。
    # ⚠️ 必须是 field(default_factory=dict)，不能写 `= {}` —— 后者是 dataclass 的
    #    可变默认值错误，在**类创建时**就抛，于是 config.py 整个 import 不了
    #    （全仓用例一起 error，而不只是这条红的）。
    # 为什么按角色分而不是一个全局标量：换装 key 只在**角色内**唯一（`default`
    #    每个角色都有），摊平成一个标量后 凯尔希 的档会落到 银狼 头上 ——
    #    本仓"名字和人物对不上"那一族的又一扇门。
    pet_outfits: Dict[str, str] = field(default_factory=dict)

    # 桌宠（桌面浮层）：启动时是否显示（默认显示）。
    # 输入行的宠物键能临时开合，但那个状态各进程内有效、不落盘 —— 关掉重启又
    # 出现在桌面上。2026-10-29 实机反馈要的是「记住的选择」：设置页与宠物键都
    # 写这一格，启动时按它决定要不要 show()。
    pet_enabled: bool = True

    # 三档主角（2026-10-31 D-3，定调 11）：对话舱宽度档 map/even/chat。
    # 落盘走这里而不是 ConfigManager.set 的自由路径 —— 自由键会被 from_dict
    # 丢掉（本次实测：set 后重读回到缺省值）。缺省"均衡"。
    graph_mode: str = "even"

    # 语音配置
    tts_enabled: bool = True
    auto_speak: bool = True
    gpt_sovits_enabled: bool = False

    # 本地模型配置
    local_model_path: str = ''
    local_n_gpu_layers: int = 33
    local_n_ctx: int = 32768
    local_n_threads: int = 6
    local_temperature: float = 0.7
    local_chat_template: str = ''

    # 高级配置
    max_retries: int = 3
    request_timeout: int = 30
    enable_analytics: bool = False
    log_level: str = "INFO"

    # 会话状态（启动恢复）
    last_persona: str = ""
    last_session_id: str = ""

    # QQ 桥接（B2）。**必须进 dataclass**：save_config() 从 to_dict() 重新
    # 生成整份文件，不在这里登记的顶层键会在任何一次"改设置并保存"时被静默
    # 抹掉 —— 症状是重开程序后 token 变空、桥接再也起不来。
    qq_bridge: Dict[str, Any] = field(default_factory=dict)
    # 多开（2026-11-03）：一个号一个角色，每条只写差异字段，其余从上面那块
    # 继承。**必须声明在这里**，否则 `to_dict/from_dict` 会把它丢掉 ——
    # 文件里明明写着，`get("qq_bridges")` 却返回 None，表现为"多开配了没效果"
    # 而且日志里一切正常（退回单桥，只有主号在听）。
    qq_bridges: List[Dict[str, Any]] = field(default_factory=list)

    # QQ 空间发说说（B4）。同样必须进 dataclass：save_config() 整份重写，
    # 不登记的顶层键会被下一次"改设置并保存"静默抹掉。
    # 字段：enabled / max_per_day / min_interval_min / consider_gap_min / lookback_hours
    qzone: Dict[str, Any] = field(default_factory=dict)

    # 工具权限（2026-10-27）。`groups` 决定她能看见哪些工具组，
    # `allow_destructive` 决定 destructive 闸是否放行。**必须登记**：不登记
    # 的话 ConfigManager.set() 的整份 to_dict/from_dict 往返会把它抹掉，
    # 症状是设置页点了"允许操作电脑"，重启后又变回关闭。
    tools: Dict[str, Any] = field(default_factory=dict)

    # 主动行为（2026-10-27）。peer_dm = 好感度够了她主动私聊别人。
    proactive: Dict[str, Any] = field(default_factory=dict)

    # 技能包 / 定时任务（2026-10-27）。不登记的话 save_config() 会把它们抹掉。
    skills: Dict[str, Any] = field(default_factory=dict)
    future_tasks: Dict[str, Any] = field(default_factory=dict)
    content_intake: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "api": {
                "claude_api_key": self.claude_api_key,
                "openai_api_key": self.openai_api_key,
                "deepseek_api_key": self.deepseek_api_key,
                "default_provider": self.default_provider,
                "claude_model": self.claude_model,
                "openai_model": self.openai_model,
                "deepseek_model": self.deepseek_model,
                "deepseek_vision_model": self.deepseek_vision_model,
                "thinking_mode": self.thinking_mode,
                "thinking_effort": self.thinking_effort,
                "claude_base_url": self.claude_base_url,
                "openai_base_url": self.openai_base_url,
                "deepseek_base_url": self.deepseek_base_url
            },
            "chat": {
                "default_persona": self.default_persona,
                "max_history": self.max_history,
                "auto_scroll": self.auto_scroll,
                "show_timestamps": self.show_timestamps,
                "typing_effect": self.typing_effect,
                "game_mode_enabled": self.game_mode_enabled,
                "game_mode_hotkey": self.game_mode_hotkey,
                "game_name": self.game_name
            },
            "ui": {
                "theme": self.theme,
                "font_size": self.font_size,
                "window_width": self.window_width,
                "window_height": self.window_height,
                "language": self.language,
                # dict(...) 不是装饰：不加的话递出去的是**活着的那个字典**，
                # ConfigManager.set 会改到它 = 绕过 save_config 的"改了没存"。
                "pet_outfits": dict(self.pet_outfits),
                "pet_enabled": self.pet_enabled,
                "graph_mode": self.graph_mode,
            },
            "voice": {
                "tts_enabled": self.tts_enabled,
                "auto_speak": self.auto_speak,
                "gpt_sovits_enabled": self.gpt_sovits_enabled
            },
            "local": {
                "model_path": self.local_model_path,
                "n_gpu_layers": self.local_n_gpu_layers,
                "n_ctx": self.local_n_ctx,
                "n_threads": self.local_n_threads,
                "temperature": self.local_temperature,
                "chat_template": self.local_chat_template
            },
            "advanced": {
                "max_retries": self.max_retries,
                "request_timeout": self.request_timeout,
                "enable_analytics": self.enable_analytics,
                "log_level": self.log_level
            },
            "state": {
                "last_persona": self.last_persona,
                "last_session_id": self.last_session_id
            },
            "qq_bridge": dict(self.qq_bridge),
            "qq_bridges": _as_bridge_rows(self.qq_bridges),
            "qzone": dict(self.qzone),
            "tools": dict(self.tools),
            "proactive": dict(self.proactive),
            "skills": dict(self.skills),
            "future_tasks": dict(self.future_tasks),
            "content_intake": dict(self.content_intake),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'AppConfig':
        """从字典创建"""
        api = data.get("api", {})
        chat = data.get("chat", {})
        ui = data.get("ui", {})
        local = data.get("local", {})
        voice = data.get("voice", {})
        advanced = data.get("advanced", {})
        state = data.get("state", {})

        return cls(
            # API配置
            claude_api_key=api.get("claude_api_key", ""),
            openai_api_key=api.get("openai_api_key", ""),
            deepseek_api_key=api.get("deepseek_api_key", ""),
            default_provider=api.get("default_provider", "claude"),
            claude_model=api.get("claude_model", "claude-sonnet-5-5"),
            openai_model=api.get("openai_model", "gpt-5.5"),
            deepseek_model=api.get("deepseek_model", "deepseek-v4-pro"),
            deepseek_vision_model=api.get("deepseek_vision_model", "deepseek-flash"),
            thinking_mode=api.get("thinking_mode", "auto"),
            thinking_effort=api.get("thinking_effort", "high"),
            claude_base_url=api.get("claude_base_url", ""),
            openai_base_url=api.get("openai_base_url", ""),
            deepseek_base_url=api.get("deepseek_base_url", ""),

            # 聊天配置
            default_persona=chat.get("default_persona", "普瑞赛斯"),
            max_history=chat.get("max_history", 500),
            auto_scroll=chat.get("auto_scroll", True),
            show_timestamps=chat.get("show_timestamps", True),
            typing_effect=chat.get("typing_effect", True),
            game_mode_enabled=chat.get("game_mode_enabled", True),
            game_mode_hotkey=chat.get("game_mode_hotkey", "Ctrl+G"),
            game_name=chat.get("game_name", "三角洲行动（烽火模式）"),

            # UI配置
            theme=ui.get("theme", "dark"),
            # 默认值必须与 UIConfig.font_size 的默认值同源(13) —— 两处各写一个数
            # 就是"改了上面漏了下面", 而症状只在**全新安装**上出现(有 settings.json
            # 的老机器读的是盘上那个值, 一辈子碰不到这条)。
            font_size=ui.get("font_size", 13),
            window_width=ui.get("window_width", 1200),
            window_height=ui.get("window_height", 800),
            language=ui.get("language", "zh-CN"),
            pet_outfits=_str_map(ui.get("pet_outfits")),
            # ⚠️ 这里**不做**取值校验 —— 字段级往返门禁(test_config 的
            # roundtrip_covers_every_field)要求任意探针值都能活着走完往返；
            # 非法档位的归一化归应用层(main_window._apply_graph_mode 已做)。
            graph_mode=str(ui.get("graph_mode", "even") or "even"),
            pet_enabled=bool(ui.get("pet_enabled", True)),

            # 语音配置
            tts_enabled=voice.get("tts_enabled", True),
            auto_speak=voice.get("auto_speak", True),
            gpt_sovits_enabled=voice.get("gpt_sovits_enabled", False),

            # 本地模型配置
            local_model_path=local.get("model_path", ""),
            local_n_gpu_layers=local.get("n_gpu_layers", 33),
            local_n_ctx=local.get("n_ctx", 32768),
            local_n_threads=local.get("n_threads", 6),
            local_temperature=local.get("temperature", 0.7),
            local_chat_template=local.get("chat_template", ""),

            # 高级配置
            max_retries=advanced.get("max_retries", 3),
            request_timeout=advanced.get("request_timeout", 30),
            enable_analytics=advanced.get("enable_analytics", False),
            log_level=advanced.get("log_level", "INFO"),

            # 会话状态
            last_persona=state.get("last_persona", ""),
            last_session_id=state.get("last_session_id", ""),

            # QQ 桥接（原样透传，校验在 services/qq_bridge.QqBridgeSettings）
            qq_bridge=dict(data.get("qq_bridge") or {}),
            qq_bridges=_as_bridge_rows(data.get("qq_bridges")),
            # QQ 空间说说（原样透传，消费方 services/qzone_publisher）
            qzone=dict(data.get("qzone") or {}),
            # 工具权限 / 主动行为（原样透传，消费方 services/permissions、
            # services/proactive_peers）
            tools=dict(data.get("tools") or {}),
            proactive=dict(data.get("proactive") or {}),
            skills=dict(data.get("skills") or {}),
            future_tasks=dict(data.get("future_tasks") or {}),
            content_intake=(dict(data["content_intake"])
                            if isinstance(data.get("content_intake"), dict) else {}),
        )


def _merge_edits(latest, previous, current):
    """把当前实例确实修改过的字段合并到最新磁盘版本。"""
    for key in previous.keys() - current.keys():
        latest.pop(key, None)
    for key, value in current.items():
        if key in previous and previous[key] == value:
            continue
        if isinstance(value, dict) and isinstance(previous.get(key), dict):
            if not isinstance(latest.get(key), dict):
                latest[key] = {}
            _merge_edits(latest[key], previous[key], value)
        else:
            latest[key] = value


class ConfigManager:
    """配置管理器"""

    def __init__(self, config_path: str = None):
        if config_path is None:
            config_path = self._resolve_config_path()
        self.config_path = config_path
        self.config = self._load_config()
        self._saved_state = deepcopy(self.config.to_dict())

    @staticmethod
    def _resolve_config_path() -> str:
        """在 PyInstaller 打包时也能正确找到配置文件"""
        import sys
        from pathlib import Path
        from ..utils.path_utils import bundle_root, project_root

        # 使用应用根目录的绝对路径，避免 CWD 变化导致配置丢失
        _base = project_root()

        # 优先使用应用目录下的可写配置
        cwd_config = str(_base / "config" / "settings.json")
        if os.path.exists(cwd_config):
            return cwd_config

        # 回退：PyInstaller bundled 路径（只读资源区，走 bundle_root()）
        if getattr(sys, 'frozen', False):
            bundled = bundle_root()
            for candidate in [
                str(bundled / '_internal' / 'config' / 'settings.json'),
                str(bundled / 'config' / 'settings.json'),
            ]:
                if os.path.exists(candidate):
                    return candidate

        return cwd_config  # 返回应用目录路径（即使不存在，后续会创建默认配置）

    @property
    def _writeable_config_path(self) -> str:
        """返回可写的配置文件路径（打包后 bundler 目录只读）"""
        if getattr(sys, 'frozen', False):
            from pathlib import Path
            return str(Path(sys.executable).parent / "config" / "settings.json")
        return self.config_path

    def _load_config(self) -> AppConfig:
        """加载配置"""
        if os.path.exists(self.config_path):
            try:
                with open(self.config_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    self._saved_state = deepcopy(AppConfig.from_dict(data).to_dict())
                    data, changed = _migrate_retired_models(data)
                    cfg = AppConfig.from_dict(data)
                    if changed:
                        # 迁移结果要落盘，否则每次启动都要重算，而且用户
                        # 在设置面板里看到的一直是坟场名。
                        try:
                            self.config = cfg
                            self.save_config()
                        except Exception as e:
                            print(f"模型名迁移保存失败: {e}")
                    return cfg
            except Exception as e:
                print(f"加载配置文件失败: {e}")

        # 返回默认配置
        return AppConfig()

    def _encrypt(self, plaintext: str) -> str:
        """DPAPI 加密（绑定当前 Windows 用户）"""
        if not plaintext or not ENABLE_ENCRYPTION:
            return plaintext
        try:
            return base64.b64encode(_dpapi_protect(plaintext.encode('utf-8'))).decode('ascii')
        except Exception:
            # DPAPI 不可用时降级为明文（非 Windows 环境）
            return plaintext

    def _decrypt(self, ciphertext: str) -> str:
        """DPAPI 解密"""
        if not ciphertext or not ENABLE_ENCRYPTION:
            return ciphertext
        try:
            return _dpapi_unprotect(base64.b64decode(ciphertext)).decode('utf-8')
        except Exception:
            # 解密失败返回原始文本（可能是明文）
            return ciphertext

    def save_config(self):
        """保存配置（加密敏感信息）"""
        from ..utils.atomic_json import save_json_atomic
        from ..utils.state_lock import state_lock
        from pathlib import Path
        target = Path(self._writeable_config_path)
        with state_lock(target):
            current = self.config.to_dict()
            existing = json.loads(target.read_text(encoding="utf-8")) if target.exists() else {}
            merged = AppConfig.from_dict(existing).to_dict()
            _merge_edits(merged, getattr(self, "_saved_state", {}) if target.exists() else {}, current)
            for key in ("claude_api_key", "openai_api_key", "deepseek_api_key"):
                value = merged["api"].get(key)
                if value:
                    merged["api"][key] = self._encrypt(self._decrypt(value))
            save_json_atomic(target, {**existing, **merged})
            self.config = AppConfig.from_dict(merged)
            self._saved_state = deepcopy(self.config.to_dict())

    def get_api_key(self, provider: str) -> str:
        """获取API密钥（环境变量优先，其次读取配置并解密）"""
        # 1) 环境变量优先
        for env_name in _ENV_API_KEYS.get(provider, ()):
            env_val = os.environ.get(env_name)
            if env_val:
                return env_val

        # 2) 配置文件
        if provider == "claude":
            ciphertext = self.config.claude_api_key
        elif provider == "openai":
            ciphertext = self.config.openai_api_key
        elif provider == "deepseek":
            ciphertext = self.config.deepseek_api_key
        else:
            return ""

        if not ciphertext:
            return ""
        if not ENABLE_ENCRYPTION:
            return ciphertext

        try:
            decrypted = self._decrypt(ciphertext)
            return decrypted if decrypted else ciphertext
        except Exception:
            return ciphertext  # 可能是未加密的明文

    def set_api_key(self, provider: str, api_key: str):
        """设置API密钥（会自动加密）"""
        if provider == "claude":
            self.config.claude_api_key = api_key
        elif provider == "openai":
            self.config.openai_api_key = api_key
        elif provider == "deepseek":
            self.config.deepseek_api_key = api_key

    def get(self, key_path: str, default=None) -> Any:
        """获取配置值"""
        keys = key_path.split('.')
        value = self.config.to_dict()

        for k in keys:
            if isinstance(value, dict) and k in value:
                value = value[k]
            else:
                return default

        # 如果是API密钥，需要解密
        if key_path in ["api.claude_api_key", "api.openai_api_key", "api.deepseek_api_key"]:
            if "claude" in key_path:
                return self.get_api_key("claude")
            elif "openai" in key_path:
                return self.get_api_key("openai")
            elif "deepseek" in key_path:
                return self.get_api_key("deepseek")

        return value

    def set(self, key_path: str, value: Any):
        """设置配置值"""
        keys = key_path.split('.')
        config_dict = self.config.to_dict()
        data = config_dict

        # 遍历创建嵌套字典
        for k in keys[:-1]:
            if k not in data:
                data[k] = {}
            data = data[k]

        data[keys[-1]] = value

        # 更新配置对象
        self.config = AppConfig.from_dict(config_dict)
        self.save_config()

    def reload(self):
        """重新加载配置"""
        self.config = self._load_config()
        self._saved_state = deepcopy(self.config.to_dict())
