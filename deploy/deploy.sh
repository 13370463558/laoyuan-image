#!/usr/bin/env bash
# Laoyuan Image 生产部署脚本（幂等）。
#
# 该脚本会修改系统状态：安装 systemd 服务、修改 nginx、申请证书、启动服务。
# 执行前必须获得用户明确批准。
#
# 用法：
#   DOMAIN=image.example.com EXPECTED_IP=203.0.113.10 bash deploy/deploy.sh
#   SKIP_CERTBOT=1 bash deploy/deploy.sh
#   DNS_ONLY_CHECK=1 bash deploy/deploy.sh
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/laoyuan-image}"
DOMAIN="${DOMAIN:-image.example.com}"
EXPECTED_IP="${EXPECTED_IP:-}"
CERTBOT_EMAIL="${CERTBOT_EMAIL:-admin@example.com}"
APP_PORT="${APP_PORT:-7866}"
SERVICE=laoyuan-image
NGINX_SITE=/etc/nginx/sites-available/laoyuan-image

cd "$APP_DIR"

log() { printf '[deploy] %s\n' "$*"; }
die() { printf '[deploy] ERROR: %s\n' "$*" >&2; exit 1; }

# 1. Python 虚拟环境与依赖
if [ ! -x .venv/bin/uvicorn ]; then
  log "创建 venv 并安装依赖"
  python3 -m venv .venv
  .venv/bin/pip install -r requirements.txt
else
  log "venv 已存在，跳过创建"
fi

# 运行数据目录（服务默认以 www-data 运行）
mkdir -p data
sudo chown -R www-data:www-data data

# 2. systemd 服务
if ! cmp -s deploy/laoyuan-image.service "/etc/systemd/system/${SERVICE}.service"; then
  log "安装 systemd 服务"
  sudo cp deploy/laoyuan-image.service "/etc/systemd/system/${SERVICE}.service"
  sudo systemctl daemon-reload
  CHANGED=1
else
  log "systemd 服务文件无变化"
  CHANGED=0
fi

# 3. DNS 检查（A 记录需在 DNS 服务商处手动添加）
if [ -z "$EXPECTED_IP" ]; then
  log "未设置 EXPECTED_IP，跳过严格 DNS 比对（可设置 EXPECTED_IP 启用检查）"
else
  resolved=$(getent ahostsv4 "$DOMAIN" | awk 'NR==1{print $1}')
  if [ "$resolved" != "$EXPECTED_IP" ]; then
    log "警告：$DOMAIN 当前解析为 '${resolved:-<无>}'，预期 $EXPECTED_IP"
    log "请先在 DNS 服务商处添加 A 记录：$DOMAIN -> $EXPECTED_IP"
    if [ "${DNS_ONLY_CHECK:-0}" = "1" ]; then
      exit 1
    fi
  else
    log "DNS 检查通过：$DOMAIN -> $resolved"
  fi
fi

# 4. nginx 站点
if ! cmp -s deploy/nginx.conf "$NGINX_SITE"; then
  log "安装 nginx 站点配置"
  sudo cp deploy/nginx.conf "$NGINX_SITE"
  sudo ln -sfn "$NGINX_SITE" /etc/nginx/sites-enabled/laoyuan-image
  sudo nginx -t
  sudo systemctl reload nginx
else
  log "nginx 站点配置无变化"
  if [ ! -e /etc/nginx/sites-enabled/laoyuan-image ]; then
    sudo ln -sfn "$NGINX_SITE" /etc/nginx/sites-enabled/laoyuan-image
    sudo nginx -t
    sudo systemctl reload nginx
  fi
fi

# 5. 证书
if [ "${SKIP_CERTBOT:-0}" != "1" ]; then
  if [ -d "/etc/letsencrypt/live/$DOMAIN" ]; then
    log "证书已存在，跳过 certbot"
  else
    log "申请证书：$DOMAIN"
    sudo certbot --nginx -d "$DOMAIN" --non-interactive --agree-tos -m "$CERTBOT_EMAIL"
    sudo nginx -t
    sudo systemctl reload nginx
  fi
else
  log "SKIP_CERTBOT=1，跳过证书步骤"
fi

# 6. 启动 / 重启服务
sudo systemctl enable "$SERVICE"
if [ "${CHANGED:-0}" = "1" ] || ! systemctl is-active --quiet "$SERVICE"; then
  sudo systemctl restart "$SERVICE"
else
  sudo systemctl start "$SERVICE"
fi

# 7. 健康检查
sleep 1
curl -fsS "http://127.0.0.1:${APP_PORT}/healthz"
printf '\n'
log "完成"
