#!/bin/bash
# 普瑞赛斯 微信桥接 — 云服务器一键部署脚本
# 用法: bash setup_server.sh
# 适用于 Ubuntu 22.04+

set -e

echo "=== 普瑞赛斯 微信桥接 服务器部署 ==="

# 1. 系统更新和依赖
echo "[1/5] 安装系统依赖..."
sudo apt-get update -qq
sudo apt-get install -y -qq python3 python3-pip python3-venv git screen

# 2. 克隆项目（如果还没克隆）
cd ~
if [ ! -d "ai_chat_companion" ]; then
    echo "[2/5] 克隆项目..."
    # 替换为你的 git 仓库地址
    # git clone <your-repo-url> ai_chat_companion
    echo "  请手动将项目文件复制到 ~/ai_chat_companion/"
    echo "  scp -r D:/puresis/ai_chat_companion/* user@server:~/ai_chat_companion/"
    exit 1
else
    echo "[2/5] 项目已存在，跳过克隆"
fi

# 3. 安装 Python 依赖
echo "[3/5] 安装 Python 依赖..."
cd ~/ai_chat_companion
pip3 install -r requirements.txt

# 4. 创建 systemd 服务（开机自启）
echo "[4/5] 配置 systemd 服务..."
SERVICE_FILE="/etc/systemd/system/puresis-wechat.service"
sudo tee "$SERVICE_FILE" > /dev/null << 'EOF'
[Unit]
Description=普瑞赛斯微信桥接
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=root
WorkingDirectory=/root/ai_chat_companion
ExecStart=/usr/bin/python3 run_wechat_bot.py --persona 银狼
Restart=always
RestartSec=10
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable puresis-wechat

echo "[5/5] 启动服务..."
sudo systemctl restart puresis-wechat

echo ""
echo "=== 部署完成 ==="
echo "查看日志:    sudo journalctl -u puresis-wechat -f"
echo "查看状态:    sudo systemctl status puresis-wechat"
echo "重启服务:    sudo systemctl restart puresis-wechat"
echo ""
echo "首次运行需要扫码登录:"
echo "  sudo journalctl -u puresis-wechat -n 20"
echo "  找到二维码链接，用手机微信扫码"
