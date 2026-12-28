# 一体化音乐服务

把「找无损专辑 -> 下载 -> 自动入库 -> 补封面歌词 -> 手机听」整条流水线打包成一个 docker compose。

## 组件
| 服务 | 作用 |
|---|---|
| Navidrome | 音乐服务器，手机/电脑客户端播放（Subsonic 协议） |
| Lidarr | 曲库管理，监控歌手新专辑，FLAC 优先质量规则 |
| slskd | Soulseek 无头客户端，无损资源下载 |
| Soularr | 桥：Lidarr 想要的专辑 -> slskd 搜索下载 -> 入库 |
| music-sidecar（自研） | 下载完成自动按标签归档到 歌手/专辑；每日补缺失封面（iTunes 高清图嵌入）和同步歌词（LRCLIB） |

## 部署
```bash
cp .env.example .env   # 填 Soulseek 账号和两个自设密码
docker compose up -d --build
```
- Navidrome: http://127.0.0.1:4533（首次打开注册管理员）
- Lidarr: http://127.0.0.1:8686（根目录选 /music，质量选 Lossless）
- slskd: http://127.0.0.1:5030
- 端口默认只绑本机，公网访问请用 Nginx 反代 + HTTPS，不要直接暴露
- Soulseek 监听端口 50301 需要在防火墙/云安全组放行，否则只能被动连接、源会变少

## 说明
- 曲库在 ./music，下载暂存在 ./downloads，sidecar 确认文件稳定 2 分钟后自动归档
- 封面/歌词补全每天跑一次，只补缺失的，不动已有文件
- Soulseek 是 P2P，速度取决于分享者的上传带宽；热门专辑源多很快，冷门 OST 可能要等
