# codex-ime-fix

修复 Linux 版 ChatGPT 桌面端 **Codex 输入框显示灰色预测时，首次中文组词多出一个字** 的问题。比如输入 `nihao` 后得到「能你好」。保留原生预测、Tab 接受和输入法的内嵌预览。

这是一个非官方、可撤销的桌面端补丁，**仅适配 Linux 版 26.1204.51411**，不适用于网页版、CLI 或 IDE 扩展。它修改系统安装目录中的共享客户端，所有使用该安装的本机用户都会生效。不会改动 Rime、IBus、其他应用或 Codex 用户配置。

**实测环境**：Ubuntu 26.04.1、GNOME Wayland、IBus + Rime（雾凇拼音）。安装后，在灰色预测可见时直接打拼音，首字不再残留，预测仍然可用。Tab 接受预测、取消组词和连续输入另有自动化测试覆盖。

## 安装

克隆仓库并执行只读检查。首次安装前应看到 `26.1204.51411: original`；已安装则显示 `patched`。版本或编辑器文件不匹配时，脚本会停止。

```bash
git clone https://github.com/siddhartha-yz/codex-ime-fix.git
cd codex-ime-fix
/usr/bin/python3 -I fix.py status
```

保存工作，完全退出 ChatGPT。检查脚本后，在此目录运行：

```bash
sudo /usr/bin/python3 -I fix.py install
```

重开桌面端。等一个回答结束，确认空输入框内出现了**可按 Tab 接受的预测**，再验证：

1. 直接打 `nihao` 并选「你好」。第一段预览不应残留。
2. 在另一条可见预测上按 Tab，确认建议填入草稿且不会自动发送。
3. 有预测时开始拼音组词，按 Esc 取消。确认能继续正常输入。

**恢复原版**：完全退出应用后执行以下命令，再重新打开。

```bash
sudo /usr/bin/python3 -I fix.py restore
```

脚本使用 Python 标准库，不联网。首次安装会在 `/usr/lib/chatgpt/resources/` 保留 `webview.asar.before-ime-fix-26.1204.51411`，校验目标模块的 ASAR 完整性并原子替换 `webview.asar`。应用更新可能覆盖补丁；不要把旧备份复制到新版本。恢复时若发现其他改动，脚本会拒绝覆盖。

## 为什么在组词开始时处理

原版会在收到键码 229 后暂时隐藏预测。如果没有这次按键事件，或组词开始得比下一次画面刷新晚，预测组件可能还在编辑器里。复现实验中，浏览器在同一串拼音里开始了两次组词，第一段预览因此留在了正文。

补丁在编辑器的 `compositionstart` 捕获阶段调用原有的隐藏逻辑，早于 ProseMirror 的常规事件处理。组词结束仍由原版逻辑处理；编辑器销毁时移除监听器。不读取输入内容，也不靠删掉第一个字来纠错，所以「人人」等正常重复词可以保留。

相似问题：[Windows 语音输入首字残留](https://github.com/openai/codex/issues/67826)、[macOS 拼音首字母丢失](https://github.com/openai/codex/issues/56058)。这两个平台未测试。

## 开发者测试

在有对应版本客户端、Python 3.10+、Node.js 22 和 Google Chrome 的 Linux 机器上，以普通用户运行：

```bash
NODE_PATH=/usr/lib/chatgpt/resources/cua_node/lib/node_modules python3 -B tests/check.py
```

若系统的 Chrome 不在 `/usr/bin/google-chrome`，可用 `CHROME` 指定。测试使用本机的 `playwright-core`，不需要登录。测试从本机客户端临时加载 ProseMirror、占位符和预测模块，用简化的编辑器环境提供预测文本，在沙盒浏览器里模拟组词事件，对照原版与补丁版，并验证还原后文件逐字节一致。不打包或上传客户端资源。在自己的桌面环境中验证时，请按上面的三步操作。
