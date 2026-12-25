# 贡献指南 · Contributing

欢迎提交可复现的使用问题或小范围修复。请先用虚构文件复现。文件丢失、越界移动和隐私问题请先看 [安全说明](SECURITY.md)。

## 在本机验证

在 macOS、Python 3.9 或更高版本、支持符号链接的本地卷上，从仓库根目录执行以下命令。无需额外安装 Python 包。

```sh
python3 -B -m unittest discover -v
python3 -B examples/demo.py --undo
git diff --check
```

- 示例和测试一律使用临时目录。测试输入中不要使用实际下载目录、工作项目、个人邮箱或工程文件。
- 新的文件操作须有只读预览、操作前记录、冲突检测、撤回验证。变更归档格式时说明旧记录如何读取或拒绝。
- 请补上覆盖修复前后差异的测试，并在涉及命令行、默认设置或数据格式时同时更新两个 README。
- 提交前检查 `git diff --cached` 以及提交作者和提交者的邮箱。可以使用 [GitHub 提供的隐私地址](https://docs.github.com/zh/account-and-profile/how-tos/email-preferences/setting-your-commit-email-address)。
- 拉取请求中附上验证结果、涉及的路径范围和剩余风险。请确认有权按 [MIT](LICENSE) 贡献内容。

## English

Run the commands above from the repository root on macOS with Python 3.9+ and a local volume that supports symbolic links. Use temporary, synthetic fixtures. Never upload real files, configuration, reports, receipts, paths or personal details.

For changes that move files, include preview, write-ahead logging, conflict and rollback tests. Explain how prior records are handled. Update both READMEs for user-facing changes. Review the staged diff and commit email before submitting. Include the test results and any limits in the pull request. Contributions must be yours to share under the [MIT license](LICENSE).

[Tests](.github/workflows/test.yml) run on public pushes to main and pull requests. Private copies require a manual dispatch to use hosted runners.
