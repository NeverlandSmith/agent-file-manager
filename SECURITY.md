# 安全与隐私 · Security and privacy

## 文件出现异常时

停止运行其他整理工具和定时任务。保留原件、配置、恢复目录及所有日志，先运行只读的 `pending`、`recover-check` 或 `check`。遇到冲突不要覆盖文件。参阅[恢复指南](docs/recovery.md)。

请将潜在的文件丢失、越界写入、链接替换和隐私泄露作为安全问题处理。请勿在公开 Issue 上传真实文件、路径、截图、归档索引、恢复记录、环境变量或个人联系方式。

1. 优先使用仓库 Security 页的 [Report a vulnerability](https://github.com/NeverlandSmith/agent-file-manager/security/advisories/new) 私下报告（如已启用）。
2. 如果该入口不可用，仅在 Issue 中请求维护者建立私密沟通渠道，不要附加敏感细节。
3. 私下提供版本、系统、预期结果，以及用虚构文件构造的最小复现。涉及数据风险时说明是否已有独立备份。

## 使用边界

仅使用自己掌控的本地配置和恢复目录。索引、计划、收据和命令输出包含真实路径。工具不会主动上传数据。若目录位于云盘，系统同步服务仍可能上传内容。符号链接会直接打开原件。恢复区可能是旧版入口的唯一目标，不能作为缓存删除。请保留独立备份。

## English

Stop other writers and preserve the original files, configuration and recovery directory. Use the read-only checks before any recovery attempt. If a check detects a conflict, preserve both files.

Use **Report a vulnerability** under Security when enabled. Otherwise open a minimal issue asking for a private reporting channel, without posting sensitive details. Privately provide the version, OS and a synthetic reproducer. Never publish real paths, logs, receipts, documents or screenshots. Use trusted local directories and independent backups. A cloud sync client can still upload files stored in its folders. Links open the originals, and the recovery area may still be in use.

## 本机面板

面板仅绑定 127.0.0.1。启动地址含会话密钥，请勿把终端截图、地址和配置备份粘贴到 Issue。关闭浏览器标签不会立即退出服务。请用面板右上角的电源按钮或终端 Control-C 关闭，空闲 30 分钟后服务也会退出。不要把服务端口映射到网络。

The panel listens only on loopback. Keep its session URL private, do not forward the port, and use the power button or Control-C to stop the service. Idle sessions expire after 30 minutes.
