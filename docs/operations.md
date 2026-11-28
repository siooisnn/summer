# Summer 当前运维说明

核对日期：2026-11-28（北京时间）。这里的 Summer 指独立主 Summer。

- 主机：AWS Lightsail 东京，实例 `iooi`，静态 IPv4 `54.92.114.65`。
- Windows 连接：`ssh iooi-aws`，使用 `ubuntu`、端口 `2222` 和本机配置的私钥。
- 源码工作区：`/home/claude-iooi/workspaces/summer`；生产程序：`/opt/summer`；唯一生产记忆源：`/opt/summer/data`。
- 桌面 `C:\Users\86158\Desktop\summer` 可能比服务器源码旧；此次只同步运维文档，没有把旧桌面源码覆盖到服务器。
- 公网 MCP：`https://summer.sioois.cc/mcp`；健康检查：`https://summer.sioois.cc/health`。
- iooi 内部走 `127.0.0.1:8765`。令牌保存在私密配置中，不提交 Git。
- 当前 PM2 服务名为 `summer`，由 root 管理。源码编辑不会自动部署，发布必须走既有受控流程并取得本次用户授权。
- iooi 的日常发布只重启 `iooi`，不要顺带重启 Summer。完整主机与发布约束见同级 iooi 仓库的 `SERVER.md` 和 `AGENTS.md`。

## 备份

- 本地脚本 `/opt/summer/scripts/backup_summer.sh`，输出 `/opt/summer-backups/`，保留最近 30 个归档。
- 主机时区 UTC，每日 03:20、19:20 执行本地备份（北京时间 11:20、次日 03:20）。
- 加密异地脚本 `/opt/summer/scripts/backup_summer_offsite.sh`，每日 03:40 UTC（北京时间 11:40）调度；成功与否以日志和备份仓库为准。
- 恢复私钥留在服务器之外；不要把恢复密钥、令牌、数据或带凭据配置写进源码库。
- Windows 最终迁移备份：`C:\Users\86158\Desktop\iooi迁移备份-20261128`，附 SHA-256 清单；独立 ZIP 在桌面 `Summer迁移备份-20261128-000427`。
- 归档是对应时刻的快照。恢复前先保全 AWS 最新数据，暂停写入并核对哈希，不能直接覆盖新的记忆。

## 迁移范围

- 原 Vultr `167.179.86.227` 已由用户于 2026-11-28 销毁；不要再连接旧 IP，原地回退已不可用。
- SummerGPT 仅独立备份旧数据，未启动服务，未与主 Summer 合并。Telegram 和小红书服务未迁入。
- 博客在另一台独立服务器，未在本次迁移中操作，计划由用户 2026-12-01 自行关闭。
- 本次修改没有调用 Summer 记忆写入工具，也没有修改任何记忆内容或源码行为。
