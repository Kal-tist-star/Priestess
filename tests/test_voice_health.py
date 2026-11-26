# -*- coding: utf-8 -*-
"""语音模块门禁(G1-G4) —— 2026-09-21 语音体检产出

背景: 系统代理(HTTP_PROXY=127.0.0.1:port, NO_PROXY 空)会截胡 localhost 请求,
把「上游拒绝」包装成 502 —— gpt_sovits.is_ready 曾只 try 不看状态码而误判在线。
"""
import types

from src.services import gpt_sovits_service as gs
from src.services import cosyvoice_service as cv


class _FakeResp:
    def __init__(self, status):
        self.status_code = status


def _patch_session(monkeypatch, status, target, attr="_SESSION"):
    holder = types.SimpleNamespace()
    holder.calls = []

    def fake_get(url, **kwargs):
        holder.calls.append((url, kwargs))
        return _FakeResp(status)

    sess = types.SimpleNamespace(get=fake_get, post=fake_get,
                                 trust_env=getattr(target, attr).trust_env)
    monkeypatch.setattr(target, attr, sess, raising=False)
    return holder


def test_g1_gptsovits_502_is_not_ready(monkeypatch):
    """核心回归: 代理 502 不得误判在线"""
    holder = _patch_session(monkeypatch, 502, gs)
    svc = gs.GptSovitsService.__new__(gs.GptSovitsService)
    assert gs.GptSovitsService.is_ready(svc) is False
    assert holder.calls, "探活请求应发出"


def test_g2_gptsovits_200_is_ready(monkeypatch):
    holder = _patch_session(monkeypatch, 200, gs)
    svc = gs.GptSovitsService()
    assert svc.is_ready() is True
    assert gs.is_available() is True
    assert [url.rsplit('/', 1)[-1] for url, _ in holder.calls] == ['docs', 'docs']


def test_g3_cosyvoice_status_gate(monkeypatch):
    c = cv.CosyVoiceService.__new__(cv.CosyVoiceService)
    _patch_session(monkeypatch, 502, cv.CosyVoiceService)
    assert cv.CosyVoiceService.is_ready(c) is False
    _patch_session(monkeypatch, 200, cv.CosyVoiceService)
    assert cv.CosyVoiceService.is_ready(c) is True


def test_g4_sessions_bypass_system_proxy():
    """防回归: 两个 _SESSION 必须 trust_env=False(否则系统代理重新截胡)"""
    assert gs._SESSION.trust_env is False
    assert cv.CosyVoiceService._SESSION.trust_env is False
