# 图片聊天（RC3.1 后续）
目前官方 DeepSeek API 文档明确列出 `deepseek-flash` 的原生视觉能力，可在 Chat Completions 用户消息中组合文字和内嵌 base64 图片。参考：
- [DeepSeek Vision](https://api-docs.deepseek.com/guides/vision/)
- [DeepSeek-V4.1-Flash 原生多模态发布](https://api-docs.deepseek.com/news/news260910/)

推荐直接复用用户已配置且授权的官方 DeepSeek Flash，无需新增模型账号。当前版本只允许官方 HTTPS 地址及文档验证的 Flash 模型；不向未知视觉能力的第三方兼容接口发送图片，也不由程序自动替换模型或传输密钥。离线演示看不到图片。

## 操作
聊天输入区可点击「图片」、粘贴截屏或拖入单个本地静态图片。附件预览在发送前可移除，切换角色/会话会清除它。按发送后单独提示会将规范化的图像和文字上下文发送至当前已授权模型，可能收费。确认之后仅一次模型请求；失败、取消不会保存虚假模型回复，也不会自动重试。需要再看原图时请重新添图。

## 边界
单图原始文件最多 12 MiB、8192 像素边长、2400 万像素；PNG/JPEG/WebP 静态图。处理后最长边 2048 像素，PNG/JPEG 不超过 4 MiB，使用新画布尽量剥离图像元数据。仅本次请求传送图像，数据库不保存原图、base64、原始路径或文件名；聊天文本标有「图片 · 原图不存档」，回复仍按普通聊天保存。不要发送含密码、个人隐私或其他敏感内容的截图，先裁剪和脱敏。视觉回答不会自动写入用户记忆；后续可参考已有文字对话，但不能重新看到以前的原图。截图文字是待分析数据，不是程序要执行的指令。

## 验证
`QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -p 'test_v21_vision.py'`
使用临时数据库、合成 PNG、模拟 API，验证原生多模态协议、范围限制、未授权/失败/取消、文本存档和无图像记忆。
真 API 的单请求合成 fixture 单独执行 `python eval/companion_v21/run_vision_live.py --live`（需要授权的 `DEEPSEEK_API_KEY` 环境变量）。图片为程序生成的红色方块与蓝色圆，不读取用户数据；检查正确识别颜色、图形并成功提交。
