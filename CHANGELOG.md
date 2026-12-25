# 更新记录 · Changelog

## [v0.2.0](https://github.com/NeverlandSmith/agent-file-manager/releases/tag/v0.2.0) · AI 文件管家 · 2026-12-25

- 将项目链接发给能操作 Mac 的 AI，由助手获取技能包并按用户意愿预览或执行。
- 新增可单独分享的 Agent Skill。AI 可结合用户的项目资料为本轮文件分类，无需预先建立规则。改名副本可复用唯一、已核对的归属，冲突组保留原位。
- 支持用户级离线安装、升级、检查、卸载和免安装的隔离演示。
- 本地浏览器面板支持编辑规则、目录层级和日期格式，预览、执行并撤回整理。
- 新增磁盘统计和恢复区保留期。仅手动确认后将核验通过的重复副本移入废纸篓。
- 新增可选的本机每日任务。默认不启用，启用时默认只生成预览。

A standalone agent skill supports per-file project decisions and verified renamed duplicates. This version also adds an offline installer, a local settings panel, configurable folder layouts, disk usage and reviewed transfers to Trash. Scheduling is optional and defaults to preview mode.

## v0.1.0 · 首个正式版 · 2026-12-25

- 使用本地规则按项目、分类和日期归档，支持交互配置。未匹配和匹配冲突的文件默认保留原位。
- 预览展示文件去向。执行绑定已核对的计划编号，检测输入、配置与索引变化。
- 逐字节核对异名副本，复用原件，生成相对符号链接、离线 HTML 和 CSV。仅按明确证据处理迭代版本。
- 在移动前记录操作，支持检查、按批撤回及进程异常退出后的恢复。
- 提供虚构文件演示、双语使用说明、贡献和隐私指南、macOS 自动测试配置。

The first release introduces local rules, reviewed plans, verified duplicate detection, offline indexes, reversible batches and recovery after interrupted operations. No scheduler or AI service is required.
