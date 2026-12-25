# 在 Mac 上安装或直接试用

准备 Python 3.9 或更高版本，解压后保留完整项目目录。安装器使用 Python 标准库，离线运行，不要求管理员权限。只运行来自你信任的来源的副本。

## 先看演示

双击 **试用演示.command**，或在解压目录的终端中运行以下命令。演示只在临时目录中操作虚构文件。退出时会清理这些文件。

```sh
/bin/sh "Agent File Manager.command" --demo
```

双击项目中的 **Agent File Manager.command** 可以直接打开本机配置面板。地址只适用于本机的当前会话，请勿转发。使用过程中保持终端窗口打开，结束时在该窗口按 Control-C。

## 安装到当前用户

双击 **install.command**，也可在解压目录的终端中运行下面一行。

```sh
/bin/sh install.command
```

若未检测到兼容的 Python，请先安装 [Python for macOS](https://www.python.org/downloads/macos/) 再重试。安装器校验文件，运行版本检查，完成后显示当前版本和两个入口。

| 入口 | 位置 |
| --- | --- |
| 图形面板 | 个人主目录下的 `Applications/Agent File Manager.command`，双击启动 |
| 终端命令 | `~/.local/bin/afm`，不依赖原来的解压目录 |
| 程序文件 | `~/Library/Application Support/Agent File Manager/`，请勿存入个人文件 |

安装过程不会修改 shell 配置，也不会扫描下载目录、创建分类配置或开启定时任务。之后可以移动解压目录。若终端无法识别 `afm`，使用表中的完整路径。

```sh
~/.local/bin/afm doctor
~/.local/bin/afm ui
```

`doctor` 只检查安装文件、启动入口和 Python 版本。若要验证整理规则，先选择一个独立的测试目录，在面板中保存配置并查看预览。多个整理程序应使用互不重叠的目录。

## 升级与异常排查

关闭正在运行的面板。解压新版本并再次运行新目录的 `/bin/sh install.command`。安装器先准备新副本并验证启动，然后切换入口。已有配置、归档和恢复区保留。

- 如果已有同名程序、启动入口或未登记的安装目录，请先检查来源并备份。安装器遇到冲突会停止。
- 若安装文件缺失、改动或目录中多了其他文件，请先核对和备份用户文件。恢复到原安装内容后再试。不要为升级而删除恢复区。
- Python 路径变化后，可用新解压目录的 `/bin/sh install.command` 重新安装。可用 `/bin/sh install.command doctor` 核对程序文件。
- 更换软件版本后，请重新检查本程序的定时设置。自动整理需使用已核对的配置和版本。

## 卸载

若启用了本程序的本机定时任务，请先运行 `~/.local/bin/afm schedule-off`。随后运行下面的命令，核对路径并输入 `UNINSTALL`。

```sh
~/.local/bin/afm uninstall
```

自动化卸载可明确传入 `--yes`。如果安装时使用的 Python 已移动，也可在完整的解压目录用 `/bin/sh install.command uninstall`。

卸载仅移除经过验证的程序目录及两个启动入口。配置、归档、符号链接、历史记录和恢复区会保留。如需撤回整理，请在卸载前按[恢复指南](recovery.md)核对相关批次。
