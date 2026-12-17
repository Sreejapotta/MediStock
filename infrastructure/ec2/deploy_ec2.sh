#!/usr/bin/env bash
# EC2 Deployment Script for MediStock (Ubuntu 22.04/24.04 or Amazon Linux 2023)
set -euo pipefail

APP_DIR="/opt/medistock"

echo "=== Installing system packages (Python, Nginx, Certbot) ==="
if command -v apt-get >/dev/null 2>&1; then
  sudo apt-get update -y
  sudo apt-get install -y python3 python3-venv python3-pip nginx certbot python3-certbot-nginx
elif command -v dnf >/dev/null 2>&1; then
  sudo dnf update -y
  sudo dnf install -y python3 python3-pip nginx certbot python3-certbot-nginx
fi

echo "=== Setting up Python virtual environment ==="
sudo mkdir -p "$APP_DIR"
sudo chown -R "$USER":"$USER" "$APP_DIR"
cd "$APP_DIR"

python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
pip install gunicorn

echo "=== Installing systemd service and Nginx config ==="
sudo cp infrastructure/ec2/medistock.service /etc/systemd/system/medistock.service
sudo cp infrastructure/ec2/nginx_medistock.conf /etc/nginx/conf.d/medistock.conf
sudo systemctl daemon-reload
sudo systemctl enable medistock
sudo systemctl restart medistock
sudo nginx -t
sudo systemctl enable nginx
sudo systemctl restart nginx

echo "=== Deployment complete! Verify /health on port 80 ==="
echo "For HTTPS with a custom domain, run: sudo certbot --nginx -d your-domain.com"
