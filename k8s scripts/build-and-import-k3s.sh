#!/bin/bash
set -Eeuo pipefail

# =============================================================================
# Build and Import Images to k3s on DigitalOcean Droplet
# Run as regular user with:
#   - Docker group membership
#   - Passwordless sudo for k3s commands
#
# NO_CACHE flag:
#   NO_CACHE=true ./build-and-import-k3s.sh   → passes --pull --no-cache to every build
#   ./build-and-import-k3s.sh                 → uses Docker layer cache (faster)
#
# The GitHub Actions deploy workflow always sets NO_CACHE=true to guarantee
# no stale layer sneaks through between deploys.
# =============================================================================

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

log_info()    { printf '%b\n' "${BLUE}[INFO]${NC} $1"; }
log_success() { printf '%b\n' "${GREEN}[OK]${NC} $1"; }
log_warn()    { printf '%b\n' "${YELLOW}[WARN]${NC} $1"; }
log_error()   { printf '%b\n' "${RED}[ERROR]${NC} $1"; }

# -----------------------------------------------------------------------------
# Verify passwordless sudo works
# -----------------------------------------------------------------------------
if ! sudo -n true 2>/dev/null; then
    log_error "Passwordless sudo is required."
    exit 1
fi

# -----------------------------------------------------------------------------
# Detect repo root
# -----------------------------------------------------------------------------
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

# Sanity check: readme.md is a reliable landmark for the repository root.
if [ ! -f "$REPO_ROOT/readme.md" ]; then
    log_error "Cannot find readme.md in repo root: $REPO_ROOT"
    exit 1
fi

cd "$REPO_ROOT"

# =============================================================================
# NO_CACHE flag
# =============================================================================
NO_CACHE_FLAG=""

if [ "${NO_CACHE:-false}" = "true" ]; then
    NO_CACHE_FLAG="--pull --no-cache"
    log_warn "NO_CACHE=true — all Docker layer cache will be ignored"
    log_warn "Build times will be significantly longer (10-20 min for image-service)"
fi

echo "=================================="
echo "Build & Import Images to k3s"
echo "=================================="
echo "Repo root: $(pwd)"

if [ -n "$NO_CACHE_FLAG" ]; then
    echo "Cache:     DISABLED (--pull --no-cache)"
else
    echo "Cache:     enabled"
fi

echo ""

# -----------------------------------------------------------------------------
# Verify Docker is available without sudo
# -----------------------------------------------------------------------------
if ! docker info >/dev/null 2>&1; then
    log_error "Docker is unavailable for the current user."
    log_error "Add deploy to the docker group and reconnect:"
    log_error "sudo usermod -aG docker deploy"
    exit 1
fi

# -----------------------------------------------------------------------------
# Check available RAM
# -----------------------------------------------------------------------------
FREE_MB=$(free -m | awk '/Mem:/ {print $7}')
log_info "Available RAM: ${FREE_MB}MB"

if [ "$FREE_MB" -lt 400 ]; then
    log_warn "Low RAM! Builds may be slow. Swap should help."
fi

echo ""

# =============================================================================
# Free disk BEFORE building
# =============================================================================
# The kubelet garbage-collects images when the disk passes 85% (it frees down
# to 80%), deleting every image no running pod uses. A freshly imported image
# is "unused" until the deploy restarts its pods, so a disk spike during the
# build deletes it. That happened twice:
#   prod-12 and prod-17: "Missing image: portfolio-backend:latest"
#   (journalctl -u k3s: usage=85 highThreshold=85 → "Removing image ...")
# Prod-17 also lost rancher/mirrored-pause:3.6, the sandbox image every NEW
# pod needs. Start each build from the most free space possible.
log_info "Disk usage before cleanup:"
df -h / | tail -1

# 1. Docker: only a build tool here (each image is rmi'd after import), so its
#    build cache and images are leftovers. k3s images live in containerd, a
#    separate store that Docker commands never touch.
log_info "Freeing Docker space (build cache + leftover images)..."
docker builder prune -af 2>/dev/null || true
docker image prune -af 2>/dev/null || true

# 2. System logs: journald grew to ~4 GB. Keep the newest 500 MB.
#    (Permanent cap: SystemMaxUse=500M in /etc/systemd/journald.conf)
log_info "Trimming system logs to 500 MB..."
sudo -n journalctl --vacuum-size=500M >/dev/null 2>&1 \
    || log_warn "journalctl vacuum failed, continuing (logs not trimmed)"

# 3. NOT done here: `k3s crictl rmi --prune`. Tried by hand on Dec 13: it
#    deletes EVERY image without a running container, not just old versions:
#    it also removed the pause (sandbox) image, curl, alpine:3.19 and freshly
#    built portfolio-* images that weren't deployed yet. Old <none> versions
#    are cleaned by the kubelet's own image GC instead.

log_info "Disk usage before build:"
df -h / | tail -1
echo ""

# =============================================================================
# Build images one at a time to reduce peak memory usage
# =============================================================================
# ORDER MATTERS: image-service goes FIRST.
# It is the only heavy build (1.6 GB image + several GB of build cache, plus a
# second copy while `docker save | ctr import` runs), so it causes the disk
# spike. Built first, the spike happens while none of the OTHER new images
# exist yet, so GC can't delete them. The small images (backend, postgres,
# nginx) are built after the spike, when the disk is back down.

# -----------------------------------------------------------------------------
# Image service (heavy: first)
# -----------------------------------------------------------------------------
log_info "Building image-service..."
docker build $NO_CACHE_FLAG -t portfolio-image-service:latest ./image-service
log_success "Image service built"
echo ""

# Drop ALL build cache BEFORE importing (not just entries older than 1m): the
# image-service cache is several GB and nothing reuses it. The import puts a
# 2nd 1.6 GB copy on disk (k3s), so the cache must be gone first or that
# moment becomes the disk peak, and GC could delete the image just imported
# (no pod uses it yet).
docker builder prune -af 2>/dev/null || true

log_info "Importing image-service to k3s..."
docker save portfolio-image-service:latest | sudo -n k3s ctr images import -
log_success "Image service imported"
docker rmi portfolio-image-service:latest 2>/dev/null || true   # k3s has its own copy now; free the Docker one
echo ""

log_info "Disk usage after image-service:"
df -h / | tail -1
echo ""

# -----------------------------------------------------------------------------
# Backend
# -----------------------------------------------------------------------------
log_info "Building backend image..."
docker build $NO_CACHE_FLAG -t portfolio-backend:latest ./backend
log_success "Backend image built"
echo ""

log_info "Importing backend to k3s..."
docker save portfolio-backend:latest | sudo -n k3s ctr images import -
log_success "Backend imported"
docker rmi portfolio-backend:latest 2>/dev/null || true
echo ""

docker builder prune -f --filter "until=1m" 2>/dev/null || true

# -----------------------------------------------------------------------------
# PostgreSQL (custom image with pg_cron)
# -----------------------------------------------------------------------------
log_info "Building postgres image (pg_cron enabled)..."
docker build $NO_CACHE_FLAG -t portfolio-postgres:16 ./postgres
log_success "Postgres image built"
echo ""

log_info "Importing postgres to k3s..."
docker save portfolio-postgres:16 | sudo -n k3s ctr images import -
log_success "Postgres imported"
docker rmi portfolio-postgres:16 2>/dev/null || true
echo ""

docker builder prune -f --filter "until=1m" 2>/dev/null || true

# -----------------------------------------------------------------------------
# Nginx
# -----------------------------------------------------------------------------
log_info "Building nginx..."
docker build $NO_CACHE_FLAG -t portfolio-nginx:latest ./nginx
log_success "Nginx built"
echo ""

log_info "Importing nginx to k3s..."
docker save portfolio-nginx:latest | sudo -n k3s ctr images import -
log_success "Nginx imported"
docker rmi portfolio-nginx:latest 2>/dev/null || true
echo ""

# =============================================================================
# Cleanup
# =============================================================================
log_info "Cleaning up Docker build cache..."

docker builder prune -af 2>/dev/null || true
docker image prune -f 2>/dev/null || true

log_success "Cleanup done"
echo ""

log_info "Disk usage after build:"
df -h / | tail -1
echo ""

# =============================================================================
# Verify (fail HERE, not later in the deploy)
# =============================================================================
echo "Imported images in k3s:"
sudo -n k3s ctr images ls | grep portfolio || true
echo ""

# 1. Our 4 images must all still be there. If GC removed one, stop now with a
#    clear message instead of failing later in deploy-k3s-local.sh.
MISSING=0
for img in portfolio-backend:latest portfolio-image-service:latest portfolio-nginx:latest portfolio-postgres:16; do
    if ! sudo -n k3s ctr images ls -q | grep -q "$img"; then
        log_error "Missing after build: $img (removed by kubelet image GC?)"
        log_error "Check: sudo journalctl -u k3s | grep -i 'Removing image'"
        MISSING=1
    fi
done
if [ "$MISSING" -eq 1 ]; then
    exit 1
fi

# 2. The pause (sandbox) image: every new pod needs it. GC removed it in
#    prod-17. It's public, so pull it back if it's gone.
PAUSE_IMAGE="docker.io/rancher/mirrored-pause:3.6"
if ! sudo -n k3s ctr images ls -q | grep -q "^${PAUSE_IMAGE}$"; then
    log_warn "Pause image missing (GC?), pulling ${PAUSE_IMAGE}..."
    sudo -n k3s ctr images pull "$PAUSE_IMAGE"
    log_success "Pause image restored"
fi
echo ""

echo "=================================="
echo "All images built and imported!"
echo "=================================="
echo ""
echo "Next: ./deploy-k3s-local.sh"
echo ""