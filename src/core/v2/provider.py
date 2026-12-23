"""Explicit, session-consented OpenAI-compatible transport. No SDK or secrets on disk."""
from dataclasses import dataclass,field
import json, threading, time, urllib.request, urllib.error
from urllib.parse import urlsplit
class ProviderError(RuntimeError): pass
class Cancelled(RuntimeError): pass
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kw): raise ProviderError("API 地址重定向，未转发凭据。请配置最终地址。")
@dataclass(frozen=True)
class ModelConfig:
    base_url: str
    model: str
    api_key: str = field(default="",repr=False)
    consent: bool = False
    max_tokens: int = 600
    temperature: float = 0.75
    def endpoint(self):
        u=urlsplit(self.base_url.strip())
        if u.username or u.password or u.query or u.fragment or not u.hostname:
            raise ValueError("API 地址不合法")
        if u.scheme!="https" and not (u.scheme=="http" and u.hostname in ("127.0.0.1","localhost","::1")):
            raise ValueError("仅支持 HTTPS 或本机 HTTP 地址")
        if not self.model.strip() or len(self.model)>120:raise ValueError("请输入模型名称")
        if not 32<=self.max_tokens<=2048 or not 0<=self.temperature<=1.5:raise ValueError("模型参数超出范围")
        base=self.base_url.strip().rstrip("/")
        return base if base.endswith("/chat/completions") else base+"/chat/completions"
class OpenAICompatible:
    def __init__(self,config):
        self.config=config
        self.endpoint=config.endpoint()
    def complete(self,messages,system,*,cancel=None,on_delta=None,stream=True,timeout=30,max_wait=60):
        if not self.config.consent:raise ProviderError("尚未确认向该 API 发送聊天内容")
        cancel=cancel or threading.Event()
        if cancel.is_set():raise Cancelled()
        payload={"model":self.config.model,"messages":[{"role":"system","content":system},*messages],
                         "max_tokens":self.config.max_tokens,"temperature":self.config.temperature,
                         "stream":bool(stream)}
        # Official DeepSeek V4 defaults to thinking; interactive chat uses fast
        # non-thinking for predictable token/latency bounds. Never send vendor
        # options to third-party compatible services.
        if urlsplit(self.endpoint).hostname=="api.deepseek.com" and self.config.model in ("deepseek-flash","deepseek-v4-pro","deepseek-v4-flash"):
            payload["thinking"]={"type":"disabled"}
        body=json.dumps(payload,ensure_ascii=False).encode("utf-8")
        headers={"Content-Type":"application/json","Accept":"text/event-stream, application/json"}
        if self.config.api_key:headers["Authorization"]="Bearer "+self.config.api_key
        request=urllib.request.Request(self.endpoint,data=body,headers=headers,method="POST")
        # Do not follow redirects (including credential-forwarding redirects).
        opener=urllib.request.build_opener(NoRedirect())
        total=0;parts=[]
        deadline=time.monotonic()+max_wait
        def check_wait():
            if cancel.is_set():raise Cancelled()
            if time.monotonic()>=deadline:raise ProviderError("模型响应等待超时，请稍后重试。")
        try:
            with opener.open(request,timeout=timeout) as response:
                check_wait()
                ct=response.headers.get("Content-Type","")
                if "text/event-stream" not in ct:
                    raw=response.read(1_000_001)
                    if len(raw)>1_000_000:raise ProviderError("模型回复过大")
                    data=json.loads(raw)
                    if "error" in data:raise ProviderError("模型服务返回错误")
                    text=data["choices"][0]["message"]["content"]
                    if not isinstance(text,str):raise ProviderError("模型未返回文本")
                    check_wait()
                    if on_delta:on_delta(text)
                    return text
                event_data=[];done=False
                # SSE may have multiple data lines; bound memory and reject malformed events.
                def process():
                    nonlocal total,done
                    if not event_data:return
                    payload="\n".join(event_data);event_data.clear()
                    if payload.strip()=="[DONE]":done=True;return
                    data=json.loads(payload)
                    if "error" in data:raise ProviderError("模型服务返回错误")
                    for choice in data.get("choices") or []:
                        if choice.get("index",0)!=0:continue
                        chunk=(choice.get("delta") or {}).get("content") or ""
                        if not isinstance(chunk,str):raise ProviderError("流式文本异常")
                        if chunk:
                            total+=len(chunk)
                            if total>16000:raise ProviderError("模型回复过长")
                            parts.append(chunk)
                            if on_delta:on_delta(chunk)
                        if choice.get("finish_reason"):done=True
                while True:
                    check_wait()
                    raw=response.readline(65537)
                    check_wait()
                    if len(raw)>65536:raise ProviderError("模型事件过大")
                    if not raw:break
                    line=raw.decode("utf-8").rstrip("\r\n")
                    if not line:
                        process()
                        if done:break
                    elif line.startswith("data:"):
                        event_data.append(line[5:].lstrip(" "))
                        if sum(map(len,event_data))>100_000:raise ProviderError("模型事件过大")
                process()
                check_wait()
                if not done:raise ProviderError("流式连接提前中断，未保存残缺回复")
                return "".join(parts)
        except (Cancelled,ProviderError):raise
        except urllib.error.HTTPError as e:
            # Never echo provider error body, prompts, URL credentials, or API key.
            code=e.code;e.close()
            hints={400:"请求格式错误；检查模型名称与参数。",401:"认证失败；检查 API 密钥是否正确。",402:"账户余额不足；检查 API 账户余额。",403:"访问被拒绝；检查 API 权限。",404:"地址或模型不存在；检查 API 地址和模型名称。",408:"请求超时；检查网络后重试。",422:"参数不受支持；检查模型配置。",429:"请求限流；稍等再试。",500:"模型服务故障；稍后再试。",502:"模型网关故障；稍后再试。",503:"模型服务繁忙；稍后再试。",504:"模型网关超时；稍后再试。"}
            raise ProviderError(f"模型服务 HTTP {code}："+hints.get(code,"请求失败；检查服务状态。")) from None
        except TimeoutError:
            raise ProviderError("模型等待超时，请检查网络或稍后重试。") from None
        except (urllib.error.URLError,OSError):
            raise ProviderError("模型连接失败或超时，请检查网络或 API 设置。") from None
        except (KeyError,IndexError,TypeError,ValueError,UnicodeError):
            raise ProviderError("模型返回格式不符合兼容接口。") from None
