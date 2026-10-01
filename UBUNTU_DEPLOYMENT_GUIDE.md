# 🐧 Complete Foolproof Production Deployment Guide (Ubuntu 22.04 / 24.04 LTS)

This guide provides a definitive, step-by-step procedure to deploy the **Omnichannel E-Commerce Ecosystem** (Telegram Bot, Mini App, Web Storefront, and Admin Panel) onto an Ubuntu Linux VPS or dedicated server.

---

## 📑 Deployment Steps
1. [Prerequisites & Docker Installation](#1-prerequisites--docker-installation)
2. [Cloning & Directory Setup](#2-cloning--directory-setup)
3. [Environment Variables Configuration](#3-environment-variables)
4. [Running with Docker Compose](#4-running-the-project)
5. [File Management & Backups](#5-file-management--backups)

---

## 1. Prerequisites & Docker Installation

Update system packages and install Docker:

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y curl git ufw

# Install Docker
curl -fsSL https://get.docker.com -o get-docker.sh
sudo sh get-docker.sh

# Enable Docker on boot
sudo systemctl enable docker
sudo systemctl start docker
```

## 2. Cloning & Directory Setup

Clone the repository and enter the directory:

```bash
git clone https://github.com/your-repo/store-bot.git
cd store-bot
```

**⚠️ Why do we need to create directories manually?**
If Docker Compose creates missing bind-mount directories automatically, it assigns them `root` ownership. Because our application runs as a non-root user for security, it will face a `Permission Denied` error when trying to write to the database or save images.

You must run the following commands to create and set permissions for these directories before starting the containers:

```bash
mkdir -p data uploads/products uploads/receipts
sudo chmod -R 775 data uploads
sudo chown -R $USER:$USER data uploads
```

## 3. Environment Variables Configuration

A template file named `.env.template` is provided. Copy it to `.env` and fill in your values:

```bash
cp .env.template .env
nano .env
```
Important variables:
- `BOT_TOKEN`: The token from @BotFather
- `ADMIN_IDS`: Numeric Telegram IDs for admins (comma-separated)
- `CHANNEL_ID`: Your store's channel username (e.g., @MyStore)

*Note: Never commit your `.env` file containing sensitive credentials to Git.*

## 4. Running the Project

Start the application stack using Docker Compose:

```bash
sudo docker compose up -d --build
```
To view logs and ensure everything is running smoothly:
```bash
sudo docker compose logs -f
```

## 5. File Management & Backups

Sometimes you may need to manage or delete certain files directly from the server.
All persistent data is stored in the `data/` and `uploads/` directories:
- `data/store.db`: The main SQLite database (contains products, users, and orders).
- `uploads/products/`: Uploaded product images.
- `uploads/receipts/`: Uploaded bank transfer receipt images.

**Deleting Old Receipts:**
```bash
# Clear all receipt images to free up server space
rm -rf uploads/receipts/*
```

**Full Data Backup:**
```bash
tar -czvf backup-store-$(date +%F).tar.gz data/ uploads/
```
