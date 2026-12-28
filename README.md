# WaveNest

自托管无损音乐曲库：Navidrome 播放 + Soulseek 搜索下载 + 自动补封面歌词。

轻量无损音乐服务：**只保留 Navidrome + 一个自研应用，两个容器**。

旧版是 Navidrome + Lidarr + slskd + Soularr + sidecar 五个组件，太臃肿。
新版把后四个合并成一个 Python 应用（基于 [aioslsk](https://github.com/JurgenR/aioslsk)
Soulseek 协议库），只做实际用到的功能。

## 功能

- **找专辑**：Soulseek 搜索，按完整文件夹 / FLAC 优先 / 有空位排序选源
- **下载队列**：进度、已下首数实时显示；下完自动按标签归档到 `music/<歌手>/<专辑>/`
- **补封面歌词**：入库后自动从 iTunes 补封面（嵌入+cover.jpg）、LRCLIB 补同步歌词
- **升级清理**：无损专辑入库后，可自动清理旧的低音质单曲（歌词保留，设置里开关，默认关）
- **曲库网页**：手机端优先，Apple Music 风格，5 页（曲库 / 正在播放 / 找专辑 / 下载 / 设置）
- **主题切换**：暗色 / 亮色 / 跟随系统
- **登录页**：苹果风格表单登录 + session cookie（30 天），背景是曲库封面拼贴墙
  + 毛玻璃；设置页可退出登录。账号密码在 `.env` 的 `WEB_USERNAME/WEB_PASSWORD`
- **PWA**：iPhone Safari 打开后「分享 → 添加到主屏幕」即可当 App 全屏使用，
  带红色音符图标（`tools/make_icon.py` 生成；登录背景 `login-bg.jpg` 用曲库
  cover.jpg 拼贴生成，二进制文件未入库，克隆后需自行生成或替换）
- **播放**：迷你播放器 + 正在播放页（同步歌词）；填 Navidrome 账号走 Subsonic
  流媒体 API，不填则直接播放本地文件（支持 Range 拖动）

砍掉 Lidarr 意味着没有「监控歌手自动下新专辑」和 MusicBrainz 元数据库——
实际用法是想听哪张搜哪张，Soulseek + iTunes 信息更新更快。

## 部署

```bash
cp .env.example .env   # 改好 Soulseek / 网页账号密码
docker compose up -d --build
```

- Navidrome：`127.0.0.1:4533`
- 本应用：`127.0.0.1:8687`（建议用 Nginx 反代 + HTTPS 对外，不要直接暴露）
- Soulseek 监听端口默认 `50302`，需在防火墙 / 云安全组放行 TCP；
  应用会把曲库目录共享出去（Soulseek 社区规矩，不共享会被很多用户拒绝下载）

注意：Soulseek 同一账号只能一处在线。如果还在用 slskd，给本应用单独注册一个
Soulseek 账号（新用户名+密码首次登录自动注册），不要共用。

## 结构

```
app/main.py        # HTTP 服务 + Soulseek 客户端 + 下载/归档/清理逻辑（标准库，无 Web 框架）
app/fix_meta.py    # 封面（iTunes）+ 歌词（LRCLIB）补全
app/static/index.html  # 手机端前端（单文件，暗/亮主题）
docker-compose.yml # navidrome + music-app
```
