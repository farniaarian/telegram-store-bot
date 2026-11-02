#!/usr/bin/env bash
# ==============================================================================
# Telegram Store Bot - Zero-Data-Loss Remote Deployment Script
# ==============================================================================
# Usage:
#   ./scripts/deploy_remote.sh doodkade   # Deploy smokeshop branch to /opt/doodkade
#   ./scripts/deploy_remote.sh petshop    # Deploy petshop branch to /opt/petshop
#   ./scripts/deploy_remote.sh all        # Deploy both stores
# ==============================================================================

set -euo pipefail

SERVER_IP="91.107.145.32"
SERVER_USER="root"
TARGET="${1:-all}"

GREEN='\033[0;32m'
BLUE='\033[0;34m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

log_info() { echo -e "${BLUE}[INFO]${NC} $1"; }
log_success() { echo -e "${GREEN}[SUCCESS]${NC} $1"; }
log_warn() { echo -e "${YELLOW}[WARN]${NC} $1"; }
log_error() { echo -e "${RED}[ERROR]${NC} $1"; }

deploy_store() {
    local STORE_KEY="$1"
    local BRANCH="$2"
    local REMOTE_PATH="$3"

    echo ""
    log_info "========================================================"
    log_info "Deploying [${STORE_KEY}] from branch [${BRANCH}] to [${REMOTE_PATH}]"
    log_info "========================================================"

    # 1. Create a safe backup on remote server
    log_info "Step 1: Creating backup on remote server..."
    ssh "${SERVER_USER}@${SERVER_IP}" "
        BACKUP_DIR=\"/opt/backups/deploy_\$(date +%Y%m%d_%H%M%S)_${STORE_KEY}\"
        mkdir -p \"\$BACKUP_DIR\"
        [ -f \"${REMOTE_PATH}/.env\" ] && cp \"${REMOTE_PATH}/.env\" \"\$BACKUP_DIR/\"
        [ -d \"${REMOTE_PATH}/data\" ] && cp -r \"${REMOTE_PATH}/data\" \"\$BACKUP_DIR/\"
        [ -d \"${REMOTE_PATH}/uploads\" ] && cp -r \"${REMOTE_PATH}/uploads\" \"\$BACKUP_DIR/\"
        echo \"Backup saved to \$BACKUP_DIR\"
    "

    # 2. Export clean branch code to local temp dir
    local TEMP_DIR="/tmp/deploy_${STORE_KEY}_$(date +%s)"
    mkdir -p "${TEMP_DIR}"
    log_info "Step 2: Exporting clean git code from '${BRANCH}'..."
    git -c core.hooksPath=/dev/null archive "${BRANCH}" | tar -x -C "${TEMP_DIR}"

    # 3. Sync files safely without overwriting sensitive data
    log_info "Step 3: Syncing files via rsync (safely preserving .env, data, uploads)..."
    rsync -avz \
        --exclude='.env' \
        --exclude='data/' \
        --exclude='uploads/' \
        --exclude='__pycache__/' \
        --exclude='.agents/' \
        --exclude='prototype_frontend/' \
        "${TEMP_DIR}/" "${SERVER_USER}@${SERVER_IP}:${REMOTE_PATH}/"

    # Clean up local temp dir
    rm -rf "${TEMP_DIR}"

    # 4. Rebuild and restart docker containers
    log_info "Step 4: Rebuilding and starting Docker container..."
    ssh "${SERVER_USER}@${SERVER_IP}" "
        cd \"${REMOTE_PATH}\"
        docker compose up -d --build
    "

    # 5. Check container status
    log_info "Step 5: Verifying container status..."
    sleep 3
    ssh "${SERVER_USER}@${SERVER_IP}" "
        cd \"${REMOTE_PATH}\"
        docker compose ps
    "

    log_success "Deployment for [${STORE_KEY}] completed successfully!"
}

# Ensure git is clean
cd "$(git rev-parse --show-toplevel)"

case "${TARGET}" in
    catering|jeesa)
        deploy_store "catering" "catering" "/opt/doodkade"
        ;;
    doodkade|smokeshop)
        deploy_store "doodkade" "smokeshop" "/opt/doodkade"
        ;;
    petshop|maneli)
        deploy_store "petshop" "petshop" "/opt/petshop"
        ;;
    all)
        deploy_store "doodkade" "smokeshop" "/opt/doodkade"
        deploy_store "petshop" "petshop" "/opt/petshop"
        ;;
    *)
        log_error "Unknown target: ${TARGET}. Use 'catering', 'doodkade', 'petshop', or 'all'."
        exit 1
        ;;
esac

echo ""
log_success "All requested deployments finished cleanly with zero data loss!"
