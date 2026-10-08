#!/usr/bin/env bash
# ==============================================================================
# 🚀 Turnkey Multi-Instance Store Provisioner
# Creates a brand new, fully isolated store instance on this server in seconds.
# ==============================================================================
set -e

INSTANCE_NAME="$1"
WEB_PORT="$2"
DOMAIN="$3"

if [ -z "$INSTANCE_NAME" ] || [ -z "$WEB_PORT" ]; then
    echo "Usage: $0 <instance_name> <port> [domain]"
    echo ""
    echo "Example:"
    echo "  $0 perfume_shop 8002 perfume.example.com"
    echo "  $0 tech_store 8003 tech.example.com"
    exit 1
fi

# Sanitize instance name (lowercase alphanumeric and underscores only)
CLEAN_NAME=$(echo "$INSTANCE_NAME" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9_')
if [ "$CLEAN_NAME" != "$INSTANCE_NAME" ]; then
    echo "⚠️ Warning: Instance name converted to: $CLEAN_NAME"
    INSTANCE_NAME="$CLEAN_NAME"
fi

# Base directories
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"
TARGET_DIR="${TARGET_DIR:-/opt/stores/$INSTANCE_NAME}"

echo "============================================================"
echo "📦 Provisioning New Store Instance: $INSTANCE_NAME"
echo "🔌 Internal Localhost Port: $WEB_PORT"
echo "🌐 Domain: ${DOMAIN:-'http://localhost:'$WEB_PORT}"
echo "📁 Destination Directory: $TARGET_DIR"
echo "============================================================"

# Create target directory
mkdir -p "$TARGET_DIR"
mkdir -p "$TARGET_DIR/data"
mkdir -p "$TARGET_DIR/uploads/branding"
mkdir -p "$TARGET_DIR/uploads/products"
mkdir -p "$TARGET_DIR/uploads/receipts"

# Copy essential project files
echo "📑 Copying codebase..."
cp -r "$PROJECT_ROOT/app" "$TARGET_DIR/"
cp "$PROJECT_ROOT/main.py" "$TARGET_DIR/"
cp "$PROJECT_ROOT/requirements.txt" "$TARGET_DIR/"
cp "$PROJECT_ROOT/Dockerfile" "$TARGET_DIR/"
cp "$PROJECT_ROOT/docker-compose.yml" "$TARGET_DIR/"

# Generate random secure secret key
SECRET_KEY=$(python3 -c "import secrets; print(secrets.token_hex(32))" 2>/dev/null || openssl rand -hex 32)
ADMIN_PASS=$(python3 -c "import secrets; print(secrets.token_urlsafe(12))" 2>/dev/null || openssl rand -base64 12 | tr -dc 'a-zA-Z0-9' | head -c 12)
REDIS_PASS=$(python3 -c "import secrets; print(secrets.token_hex(24))" 2>/dev/null || openssl rand -hex 24)

# Generate custom .env
ENV_FILE="$TARGET_DIR/.env"
echo "⚙️ Generating isolated .env configuration..."

cat <<EOF > "$ENV_FILE"
# ==============================================================
# Instance: $INSTANCE_NAME
# Generated on: $(date -u +"%Y-%m-%d %H:%M:%SZ")
# ==============================================================
COMPOSE_PROJECT_NAME=$INSTANCE_NAME

# Telegram Bot Token (Get from @BotFather)
BOT_TOKEN=1234567890:ChangeThisToYourBotTokenHere

# Admin Telegram IDs (comma separated)
ADMIN_IDS=123456789

# Supergroup Reporting Topics (0 to auto-create)
SUPERGROUP_ID=0
TOPIC_ORDERS_ID=0
TOPIC_RECEIPTS_ID=0
TOPIC_INVENTORY_ID=0
TOPIC_ACTIVE_ORDERS_ID=0
TOPIC_BACKUPS_ID=0
TOPIC_USERS_ID=0

# Database & Redis Cache
DATABASE_URL=sqlite+aiosqlite:///./data/store.db
REDIS_PASSWORD=$REDIS_PASS
REDIS_URL=redis://:$REDIS_PASS@redis:6379/0

# Server Binding
WEB_HOST=0.0.0.0
WEB_PORT=$WEB_PORT
WEBAPP_URL=${DOMAIN:+"https://$DOMAIN"}
WEBAPP_URL=\${WEBAPP_URL:-"http://localhost:$WEB_PORT"}

# Web Admin Credentials
WEB_ADMIN_USERNAME=admin
WEB_ADMIN_PASSWORD=$ADMIN_PASS
SECRET_KEY=$SECRET_KEY

# Store Branding
STORE_NAME="$INSTANCE_NAME Store"
STORE_SLOGAN="Quality Products with Fast Worldwide Delivery"
STORE_DESCRIPTION="Your premier destination for curated goods with guaranteed authenticity and fast delivery."
STORE_THEME_COLOR="#3b82f6"
STORE_CURRENCY=USD
STORE_CURRENCY_SYMBOL=\$
STOREFRONT_DOMAIN=${DOMAIN:-""}
STOREFRONT_URL=${DOMAIN:+"https://$DOMAIN"}
EOF

echo ""
echo "✅ Store instance '$INSTANCE_NAME' successfully created at:"
echo "   $TARGET_DIR"
echo ""
echo "🔑 Initial Web Admin Credentials:"
echo "   Username: admin"
echo "   Password: $ADMIN_PASS"
echo ""

if [ -n "$DOMAIN" ]; then
    NGINX_CONF_PATH="/etc/nginx/sites-available/$INSTANCE_NAME.conf"
    echo "============================================================"
    echo "📋 Recommended Nginx Configuration (save to $NGINX_CONF_PATH):"
    echo "============================================================"
    cat <<EOF

server {
    listen 80;
    server_name $DOMAIN;

    client_max_body_size 25M;

    location / {
        proxy_pass http://127.0.0.1:$WEB_PORT;
        proxy_http_version 1.1;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 90;
    }
}
EOF
    echo ""
    echo "To activate Nginx and issue SSL certificate:"
    echo "  sudo ln -s /etc/nginx/sites-available/$INSTANCE_NAME.conf /etc/nginx/sites-enabled/"
    echo "  sudo nginx -t && sudo systemctl reload nginx"
    echo "  sudo certbot --nginx -d $DOMAIN"
    echo ""
fi

echo "============================================================"
echo "🚀 Next Steps to Launch:"
echo "============================================================"
echo "1. Edit BOT_TOKEN and settings in:"
echo "   nano $TARGET_DIR/.env"
echo ""
echo "2. Launch the container stack:"
echo "   cd $TARGET_DIR && docker compose up -d --build"
echo ""
echo "3. Check logs:"
echo "   docker compose logs -f app"
echo "============================================================"
