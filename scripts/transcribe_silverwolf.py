"""SenseVoice 批量重转写银狼语音切片(732 条),输出 GPT-SoVITS esd 格式 + CosyVoice list 格式

用法:
    <cosyvoice-venv-python> scripts/transcribe_silverwolf.py

输出(写入 data/training_data/silver_wolf/):
    esd_v2.list        wav|speaker|lang|text   (GPT-SoVITS)
    cosyvoice.list     wav|text                (CosyVoice)
    transcribe_report.txt  空转写/异常的条目
"""
import glob
import os
import sys

import torch
import torchaudio

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'data', 'training_data', 'silver_wolf')
WAV_DIR = os.path.join(DATA_DIR, 'dataset', 'sliced_wavs')
RESAMPLE_DIR = os.path.join(DATA_DIR, 'wav16k')
SENSEVOICE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'data', 'SenseVoiceSmall')
SRC_SR = 32000
DST_SR = 16000


def resample_all():
    os.makedirs(RESAMPLE_DIR, exist_ok=True)
    files = sorted(glob.glob(os.path.join(WAV_DIR, '*.wav')))
    out = []
    for f in files:
        target = os.path.join(RESAMPLE_DIR, os.path.basename(f))
        if os.path.exists(target):
            out.append((f, target))
            continue
        wav, sr = torchaudio.load(f)
        if sr != SRC_SR or wav.size(0) > 1:
            if wav.size(0) > 1:
                wav = wav.mean(dim=0, keepdim=True)
            wav = torchaudio.functional.resample(wav, sr, DST_SR)
        torchaudio.save(target, wav, DST_SR)
        out.append((f, target))
    return out


def main():
    pairs = resample_all()
    print(f'resampled {len(pairs)} clips to 16k mono', flush=True)

    from funasr import AutoModel
    from funasr.utils.postprocess_utils import rich_transcription_postprocess

    try:
        model = AutoModel(
            model=SENSEVOICE_DIR, vad_model="fsmn-vad", device="cuda:0",
            disable_update=True, log_level="WARNING",
        )
        print('loaded local SenseVoiceSmall', flush=True)
    except Exception as e:
        print(f'local load failed ({e}); falling back to modelscope', flush=True)
        model = AutoModel(
            model="iic/SenseVoiceSmall", vad_model="fsmn-vad", device="cuda:0",
            disable_update=True, log_level="WARNING",
        )

    rows = []          # (orig_wav, text)
    empty, errors = [], []
    batch = [p[1] for p in pairs]
    for i in range(0, len(batch), 16):
        chunk = batch[i:i + 16]
        try:
            results = model.generate(input=chunk, language="zh", use_itn=False, batch_size_s=60)
        except Exception as e:
            errors.append((chunk, repr(e)))
            print('batch error', e, flush=True)
            continue
        for wav16, res in zip(chunk, results):
            try:
                items = res if isinstance(res, list) else [res]
                texts = []
                for utt in items:
                    if isinstance(utt, dict):
                        t = utt.get('text', '')
                    else:
                        t = str(utt)
                    if t:
                        texts.append(rich_transcription_postprocess(t).strip())
                text = ' '.join(x for x in texts if x)
                if not text:
                    empty.append(wav16)
                    continue
                rows.append((wav16, text))
            except Exception as e:
                errors.append((wav16, repr(e)))
        if (i // 16) % 5 == 0:
            print(f'progress {i + len(chunk)}/{len(batch)} ok={len(rows)}', flush=True)

    esd, clist = [], []
    for wav16, text in sorted(rows):
        name = os.path.basename(wav16)
        esd.append(f'{os.path.join(WAV_DIR, name)}|silver_wolf|ZH|{text}')
        clist.append(f'{os.path.join(WAV_DIR, name)}|{text}')
    with open(os.path.join(DATA_DIR, 'esd_v2.list'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(esd))
    with open(os.path.join(DATA_DIR, 'cosyvoice.list'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(clist))
    with open(os.path.join(DATA_DIR, 'transcribe_report.txt'), 'w', encoding='utf-8') as f:
        f.write(f'total {len(batch)} ok {len(rows)} empty {len(empty)} errors {len(errors)}\n')
        for e in empty:
            f.write('EMPTY ' + os.path.basename(e) + '\n')
        for c, e in errors:
            f.write('ERROR ' + repr(c[:2]) + ' ' + repr(e) + '\n')
    print(f'DONE ok={len(rows)} empty={len(empty)} errors={len(errors)}', flush=True)


if __name__ == '__main__':
    main()
