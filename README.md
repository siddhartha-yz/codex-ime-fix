# codex-ime-fix

修复 Linux 版 ChatGPT 桌面端 **Codex 输入框显示灰色预测时，首次中文组词多出一个字** 的问题。比如输入 `nihao` 后得到「能你好」。保留原生预测、Tab 接受和输入法的内嵌预览。

这是一个非官方、可撤销的 Linux 桌面端补丁，不适用于网页版、CLI 或 IDE 扩展。它修改 `/usr/lib/chatgpt/resources/` 中的共享客户端，所有使用该安装的本机用户都会生效。不会改动 Rime、IBus、其他应用或 Codex 用户配置。

## 安装：一次性修复或随软件包更新

需要系统 Python 3.10+。先在空输入框里等灰色预测出现，直接打拼音。若原版输入正常，就不需要安装。

```bash
git clone https://github.com/siddhartha-yz/codex-ime-fix.git
cd codex-ime-fix
/usr/bin/python3 -I -S fix.py status
```

`original` 表示识别到可适配的原版模块；`patched` 表示已修复。若报错，不要绕过检查。保存工作，完全退出 ChatGPT，检查脚本后**选择一种方式**：

| 方式 | 命令 |
| --- | --- |
| 仅修复当前安装（默认） | `sudo /usr/bin/python3 -I -S fix.py install` |
| 修复当前安装并开启 APT 和 dpkg 自动修复 | `sudo /usr/bin/python3 -I -S fix.py auto-enable` |

**之前只开了 APT 自动修复？** 在仓库目录执行 `git pull --ff-only`，检查新版脚本后重新运行上面的 `auto-enable`。这会补上本地 `.deb` 安装时的自动修复，也会修复已经漏掉的当前版本，不需要先卸载。已打补丁的客户端不会被重复修改。

重开桌面端。等一个回答结束，确认空输入框内出现了**可按 Tab 接受的预测**，再验证：

1. 直接打 `nihao` 并选「你好」。第一段预览不应残留。
2. 在另一条可见预测上按 Tab，确认建议填入草稿且不会自动发送。
3. 有预测时开始拼音组词，按 Esc 取消。确认能继续正常输入。

## 自动修复如何工作

适用于 Debian / Ubuntu 的 `chatgpt` 软件包。部分图形安装器（如 Ubuntu 的 AptDaemon）安装本地 `.deb` 时直接调用 `dpkg -i`，不会触发 APT 的安装后钩子。因此自动模式同时监听 APT 和 dpkg 安装、配置完成的事件。

两条路径共用一份检查记录。文件没变就跳过；文件被替换后，即使版本号没变，也会检查软件包是否安装完成、版本是否一致，再识别预测组件和组词逻辑。兼容则按新版变量名生成补丁，下次完全重启应用生效。不会中断正在运行的桌面端。

如果目标不唯一、发现已有的组词开始处理器，或代码结构无法识别，钩子会报告原因并保留原版。修复失败不会阻断 APT 或 dpkg 安装。直接覆盖应用文件、未经过包管理器的更新不会触发检查。未开启自动修复时，更新后可用 `status` 检查，若问题复现再运行 `install`。

```bash
/usr/bin/python3 -I -S fix.py auto-status  # 查看开关与最近检查结果
sudo /usr/bin/python3 -I -S fix.py auto-disable  # 停止自动修复，保留当前补丁
```

如果 `auto-status` 显示 `unchecked`，说明当前文件与上次检查记录不同，不能用旧版的 `patched` 判断当前状态。用 `status` 查看实际补丁状态，或运行 `auto-enable` 重新检查并修复。

APT 和 dpkg 以管理员身份调用系统副本，不执行工作目录里的脚本。没有常驻进程，也不会从 GitHub 自动下载或执行代码。如需更新修复器本身，请先检查新版代码，再次运行 `auto-enable`。

- APT 配置：`/etc/apt/apt.conf.d/95codex-ime-fix`
- dpkg 配置：`/etc/dpkg/dpkg.cfg.d/95codex-ime-fix`
- 系统副本：`/usr/local/lib/codex-ime-fix/fix.py`
- 最近检查结果：`/var/lib/codex-ime-fix/last.json`

## 恢复原版

完全退出 ChatGPT 后执行。第一条命令在未启用自动修复时也可以运行。

```bash
sudo /usr/bin/python3 -I -S fix.py auto-disable
sudo /usr/bin/python3 -I -S fix.py restore
```

脚本校验目标模块的 ASAR 完整性，在同一目录暂存文件，保留 `webview.asar.before-ime-fix-<版本号>` 后原子替换。自动模式成功生成新备份后，只清理它上次创建且未变动的旧版备份。手动备份会保留。恢复时会逐字节核对预期文件；遇到其他修改就停止。不要把旧版备份复制到新版本。

## 兼容性

补丁匹配代码结构，不依赖固定的文件名。能匹配不等于已完成桌面实测。

| Linux 桌面版 | 验证情况 |
| --- | --- |
| `26.1204.51411` | Ubuntu 26.04.1、GNOME Wayland、IBus + Rime（雾凇拼音）桌面实测：首字不再残留，预测仍可用。原版与补丁版自动化对照通过。 |
| `26.1212.21740` | 从官方安装包解出编辑器，在 Chromium 中复现「能你好」，修复后得到「你好」。Tab 接受预测、取消组词和还原测试通过，未进行整机升级实测。 |
| `26.1212.42035` | 本机安装版编辑器在 Chromium 中复现「能你好」，打补丁后为「你好」。Tab、取消组词、连续输入和还原测试通过。 |

## 为什么在组词开始时处理

原版会在收到键码 229 后暂时隐藏预测。如果没有这次按键事件，或组词开始得比下一次画面刷新晚，预测组件可能还在编辑器里。复现实验中，浏览器在同一串拼音里开始了两次组词，第一段预览因此留在了正文。

补丁在编辑器的 `compositionstart` 捕获阶段调用原有的隐藏逻辑，早于 ProseMirror 的常规事件处理。组词结束仍由原版逻辑处理；编辑器销毁时移除监听器。不读取输入内容，也不靠删掉第一个字来纠错，所以「人人」等正常重复词可以保留。

相似问题：[Windows 语音输入首字残留](https://github.com/openai/codex/issues/67826)、[macOS 拼音首字母丢失](https://github.com/openai/codex/issues/56058)。这两个平台未测试。

## 开发者测试

在有 Python 3.10+、Node.js 22 和 Google Chrome 的 Linux 机器上，以普通用户运行：

```bash
NODE_PATH=/usr/lib/chatgpt/resources/cua_node/lib/node_modules python3 -B tests/check.py
```

也可以在命令末尾追加已解包的 `usr/lib/chatgpt/resources` 目录，在不安装新版的情况下对照测试。请只使用可信的官方安装包。测试夹具需要加载对应版本的编辑器模块，其接口改变时可能需要同步调整。

若系统的 Chrome 不在 `/usr/bin/google-chrome`，可用 `CHROME` 指定。测试使用本机的 `playwright-core`，不需要登录。测试从本机客户端临时加载 ProseMirror、占位符和预测模块，用简化的编辑器环境提供预测文本，在沙盒浏览器里模拟组词事件，对照原版与补丁版，并验证还原后文件逐字节一致。不打包或上传客户端资源。在自己的桌面环境中验证时，请按上面的三步操作。

**APT / dpkg 集成测试**：在安装了 APT 和 dpkg 的机器上，以普通用户运行 `python3 -B tests/apt.py`，也可追加第二个版本的资源目录。测试在临时目录中创建独立的 APT 配置、dpkg 数据库和仅含测试数据的本地包，用真实的 `apt-get` 和 `dpkg -i` 复现仅开启 APT 时漏修本地升级，再验证迁移、自动修复、跳过不兼容版本、停用和回滚。它不会安装系统钩子，也不会运行官方软件包的维护脚本。
