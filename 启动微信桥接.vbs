' 普瑞赛斯微信桥接 — 无窗口后台启动
' 将此文件的快捷方式放到 shell:startup 即可开机自启
Set WshShell = CreateObject("WScript.Shell")
WshShell.Run "pythonw """ & CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName) & "\run_wechat_bot.py""", 0, False
