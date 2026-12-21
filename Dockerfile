# syntax=docker/dockerfile:1.7@sha256:a57df69d0ea827fb7266491f2813635de6f17269be881f696fbfdf2d83dda33e

# Production images for the Dazah workspace.
# Build one service image at a time with --target. Runtime configuration must be
# injected with `docker run --env-file .env` or Compose `env_file`; secrets are
# deliberately never copied into an image layer.

FROM python:3.12-slim-bookworm@sha256:782412e85d0f0984994c290652577d4018aff08145c85b262bb63dc0c7522254 AS backend

WORKDIR /app

COPY docker/apt-download.conf /etc/apt/apt.conf.d/80dazah-download
# The base image's cleanup hook otherwise empties the BuildKit package cache.
RUN rm -f /etc/apt/apt.conf.d/docker-clean

# libreoffice-writer：.doc/.wps 转 docx；draw：wmf/emf 图片转 png；
# calc：.xls/.xlsx/.csv 转 PDF（镜像页导出/模板导出/附件预览）；
# impress：.ppt/.pptx 转 PDF（附件预览）；fonts-noto-cjk 中文字体；
# catdoc/antiword 文本级兜底
# Debian Bookworm 的 GPGME 安全修复最低版本（CVE-2026-129975）。
# login 和 passwd 来自 shadow，最低修复版本见 DLA-4990-1（CVE-2026-150246）。
RUN --mount=type=cache,id=dazah-debian-apt,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,id=dazah-debian-apt-lists,target=/var/lib/apt/lists,sharing=locked \
    apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends \
        libreoffice-calc libreoffice-impress libreoffice-writer libreoffice-draw \
        fonts-noto-cjk catdoc antiword libgpgme11 libgpgmepp6 login passwd libexpat1 \
    && for package in libgpgme11 libgpgmepp6; do \
        installed_version="$(dpkg-query -W -f='${Version}' "$package")" \
        && dpkg --compare-versions "$installed_version" ge 1.18.0-3+deb12u1 \
        || { echo "$package $installed_version is below the GPGME security fix" >&2; exit 1; }; \
    done \
    && for package in login passwd; do \
        installed_version="$(dpkg-query -W -f='${Version}' "$package")" \
        && dpkg --compare-versions "$installed_version" ge 1:4.13.1+dfsg1-0+deb12u1 \
        || { echo "$package $installed_version is below the shadow security fix" >&2; exit 1; }; \
    done

# Debian Bookworm 的 Expat 安全更新，允许使用后续修复版本。
RUN installed_version="$(dpkg-query -W -f='${Version}' libexpat1)" \
    && dpkg --compare-versions "$installed_version" ge 2.5.0-1+deb12u6 \
    || { echo "libexpat1 $installed_version is below the Expat security fix" >&2; exit 1; }

RUN pip install --no-cache-dir uv==0.13.4 \
    && groupadd --system app \
    && useradd --system --gid app --create-home app \
    && mkdir -p /home/app/.config /home/app/.cache /home/app/.local/share \
    && chown -R app:app /home/app

ENV UV_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple \
    UV_EXTRA_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/ \
    UV_PYTHON=/usr/local/bin/python3 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/home/app \
    XDG_CONFIG_HOME=/home/app/.config \
    XDG_CACHE_HOME=/home/app/.cache \
    XDG_DATA_HOME=/home/app/.local/share

COPY dazah-agent-runtime/pyproject.toml /dazah-agent-runtime/pyproject.toml
COPY dazah-agent-runtime/src/ /dazah-agent-runtime/src/
COPY dazah-backend/pyproject.toml dazah-backend/uv.lock ./
RUN --mount=type=cache,id=dazah-backend-uv,target=/home/app/.cache/uv,sharing=locked \
    uv sync --frozen --no-dev

# Playwright Chromium：法规雷达与法规跟踪（CDE）的 JS 渲染站点抓取依赖；
# 浏览器装入 app 用户缓存目录并归属 app，运行时可被 Playwright 找到
RUN --mount=type=cache,id=dazah-debian-apt,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,id=dazah-debian-apt-lists,target=/var/lib/apt/lists,sharing=locked \
    .venv/bin/playwright install --with-deps chromium \
    && mkdir -p /home/app/.cache \
    && chown -R app:app /home/app/.cache/ms-playwright

COPY scripts/cd/conversion_limit.py /usr/local/bin/dazah-conversion
COPY scripts/cd/readiness.py /opt/dazah-readiness.py
RUN sed -i 's/\r$//' /usr/local/bin/dazah-conversion \
    && chmod 0755 /usr/local/bin/dazah-conversion \
    && rm /usr/bin/soffice /usr/bin/libreoffice \
    && ln -s /usr/local/bin/dazah-conversion /usr/bin/soffice \
    && ln -s /usr/local/bin/dazah-conversion /usr/bin/libreoffice

COPY --chown=app:app dazah-backend/ ./
RUN mkdir -p /app/uploads /app/storage \
    && chown app:app /app/uploads /app/storage

USER app
EXPOSE 8000
CMD [".venv/bin/uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]


FROM node:24.22.1-alpine@sha256:06d7adf3e0ef61a13f1d28682726366f97a15aa1888c934d3ecec86c33918b53 AS frontend-builder

WORKDIR /app

RUN npm install -g pnpm@10.33.0 \
    && npm config set registry https://registry.npmmirror.com

COPY dazah-frontend/package.json dazah-frontend/pnpm-lock.yaml dazah-frontend/pnpm-workspace.yaml ./
RUN --mount=type=cache,id=dazah-frontend-pnpm,target=/root/.local/share/pnpm/store,sharing=locked \
    pnpm install --frozen-lockfile

COPY dazah-frontend/ ./

ENV NODE_ENV=production
# Page metadata imports the server API helper during compilation. This local
# placeholder is scoped to the build command; the runner needs its own config.
RUN --mount=type=cache,id=dazah-frontend-next,target=/app/.next/cache,sharing=locked \
    API_BASE_URL=http://127.0.0.1:8000 pnpm build:single-host


FROM node:24.22.1-alpine@sha256:06d7adf3e0ef61a13f1d28682726366f97a15aa1888c934d3ecec86c33918b53 AS frontend

WORKDIR /app

ENV NODE_ENV=production \
    HOSTNAME=0.0.0.0 \
    PORT=3000

# The standalone server starts with Node and does not need npm or npx.
RUN rm -rf /usr/local/lib/node_modules/npm \
    && rm -f /usr/local/bin/npm /usr/local/bin/npx

COPY --from=frontend-builder --chown=node:node /app/.next/standalone ./
COPY --from=frontend-builder --chown=node:node /app/.next/static ./.next/static
COPY --from=frontend-builder --chown=node:node /app/public ./public

USER node
EXPOSE 3000
CMD ["node", "server.js"]
