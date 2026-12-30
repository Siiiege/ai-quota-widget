# AI Quota Widget

适用于 Windows 和 macOS 的桌面悬浮窗，集中显示 **Codex**、**反重力（Antigravity）** 和 **智谱（GLM Coding Plan）** 的 5 小时 / 每周剩余额度与重置倒计时。

## 界面预览

| | 深色 | 浅色 |
| :--- | :---: | :---: |
| 展开 | <img src="docs/screenshots/panel-dark.png" width="316" alt="深色额度列表"> | <img src="docs/screenshots/panel-light.png" width="316" alt="浅色额度列表"> |
| 胶囊 | <img src="docs/screenshots/capsule-dark.png" width="396" alt="深色胶囊，上排为 5 小时额度，下排为周额度"> | <img src="docs/screenshots/capsule-light.png" width="396" alt="浅色胶囊，上排为 5 小时额度，下排为周额度"> |

双击标题栏可收起为胶囊，双击胶囊可恢复展开。截图中的额度和时间均为示例。

## 特性

- **原生窗口**：Windows 使用 WebView2 和系统托盘，macOS 使用 WebKit 和菜单栏。
- **深浅双主题**可在设置顶部切换，展开和收起时沿用同一配色。
- **额度列表**按服务分行，分别显示 5 小时和周额度的剩余百分比、重置倒计时与进度条。四项服务时约为 `316 × 228 px`。
- **胶囊**上排显示 5 小时额度，下排显示周额度。四项服务时约为 `396 × 44 px`。`3h44m` 表示还剩 3 小时 44 分钟，`6d12h` 表示还剩 6 天 12 小时。未提供重置时间时显示短横线。
- **刷新失败时**保留上次成功的额度，并在对应图标上显示小钟。悬停可查看错误原因和上次成功时间。没有历史数据时显示短横线。
- **窗口操作**：支持拖动、置顶和位置记忆。界面通过本机回环地址与后台通信。
- **只读低开销**：默认每 5 分钟后台并发刷新，每 60 秒本地更新倒计时。

## 快速开始

### 下载安装

从 [最新版本](https://github.com/Siiiege/ai-quota-widget/releases/latest) 下载与电脑匹配的文件。Mac 下载包同时支持 Apple 芯片和 Intel 处理器。

| 电脑 | 下载文件 | 启动方式 |
| --- | --- | --- |
| Windows 10 / 11 x64 | `AI-Quota-Widget.exe` | 放在可写目录中，双击运行。需要 Microsoft Edge WebView2 Runtime |
| macOS 通用版 | `AI-Quota-Widget-macOS-universal.zip` | 解压，将 `AI-Quota-Widget.app` 拖到“应用程序”，双击打开 |

Mac 版使用临时签名，未经 Apple Developer ID 签名和公证。首次启动可能被系统拦截，请核对下载来源和发布页的 `SHA256SUMS.txt`，参阅 [Apple 的安全打开说明](https://support.apple.com/zh-cn/102445)。公司管理的电脑请遵循 IT 策略。

更新前先从系统托盘或菜单栏退出旧版。Windows 用户替换原目录的 EXE 即可，Mac 用户替换应用程序即可。请保留原有配置文件。

### 从源码运行

在仓库根目录执行以下命令。Windows 使用 Python 3.11，Mac 使用 python.org 的 Python 3.13 通用版。

**Windows**

```powershell
.\setup.bat
.\launch.vbs
```

**macOS**

```bash
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python app.py
```

### 构建和发布

本地打包时，先在上述虚拟环境中安装 `pyinstaller==6.22.3`。Windows 运行 `.\build_exe.ps1`，macOS 激活虚拟环境后运行 `bash scripts/build_macos.sh`。产物写入 `dist/`。

[Desktop packages](https://github.com/Siiiege/ai-quota-widget/actions/workflows/desktop.yml) 在推送代码到 `main` 或手动运行时构建 Windows 和 macOS 两种安装包，运行单元测试并启动打包后的程序。Mac 包检查每个原生二进制文件是否同时包含 arm64 和 x86_64，默认在 Intel Mac 上运行测试。手动运行时可选 `macos-26` 在 Apple 芯片上测试。仅修改 Markdown 或 `docs/` 时跳过构建。维护者确认构建通过后，向远程推送新的 `v主版本.次版本.修订号` 标签（例如 `v1.1.0`），两个平台都通过后自动发布 GitHub Release 和 SHA-256 校验文件。

## 数据来源

程序从本机读取配置，通过对应服务的接口或本地 CLI 查询额度，不修改客户端配置。

| 平台 | 读取方式 | 备注 |
| --- | --- | --- |
| **Codex** | `~/.codex/auth.json` | 401 时仅在内存尝试 refresh token（必要时回退 `~/.cc-switch/codex_oauth_auth.json`），不回写原文件 |
| **反重力（Antigravity）** | `agy usage --json` | Windows 查找 `%LOCALAPPDATA%\agy\bin\agy.exe` 和 PATH。macOS 查找 PATH、`~/.local/bin`、Homebrew 等常见路径，访达启动时可能无法读取终端的 PATH |
| **智谱（GLM Coding Plan）** | 按优先级：`config.json` → `ZHIPU_API_KEY` → `BIGMODEL_API_KEY` → `~/.zcode/v2/provider_config.json` | 国际版（Z.ai）可在 `config.json` 中将 `zhipu_usage_url` 设为 `https://api.z.ai/api/monitor/usage/quota/limit` |

## 可选配置（`config.json`）

如需隐藏某家卡片、自定义刷新间隔或单独填写智谱 Key，可复制 `config.example.json` 为 `config.json`。Windows 版放在 `app.py` 或 EXE 同目录。Mac 版首次运行后，在访达按 ⇧⌘G 前往 `~/Library/Application Support/AI-Quota-Widget/`，配置、状态和缓存均在此目录。若已有配置，直接编辑并重启应用。

```json
{
  "providers": ["codex", "antigravity", "zhipu"],
  "refresh_minutes": 5,
  "antigravity_plan": "",
  "zhipu_api_key": "",
  "zhipu_usage_url": "https://open.bigmodel.cn/api/monitor/usage/quota/limit"
}
```

## 交互说明

- **拖动与折叠**：按住顶部标题栏（或胶囊空白处）拖动，关闭时自动记住位置；双击拖动区或点击折叠/展开按钮在完整卡片与胶囊之间切换。
- **Windows 系统托盘**：启动后不会占用任务栏主位；点右上角 `—` 收起到右下角系统托盘（隐藏图标区），左键托盘图标随时显示或隐藏，右键托盘图标可切换置顶或退出。
- **macOS 菜单栏**：点击右上角 `—` 隐藏窗口，从菜单栏“AI 额度”可恢复窗口、切换置顶或退出。
- **悬停提示**：鼠标悬停任意进度条或胶囊可查看精确重置倒计时与本地重置时间。
- **右上角图标**：折叠为胶囊 / 立即刷新 / 设置 / 收起到托盘 / 退出。设置顶部可切换置顶（默认开启）和主题，点击即生效。
- **轻量设置**：可选择要显示的服务，并将自动刷新间隔设为 1–60 分钟；设置保存在本机 `config.json`，密钥仍从原有配置或环境变量读取。
- **Windows 开机自启**：按 `Win + R` 输入 `shell:startup`，将 `launch.vbs` 或 `AI-Quota-Widget.exe` 的快捷方式放入该目录即可。

## 隐私与免责声明

- 本项目为非官方个人效率工具，与 OpenAI、Google、智谱 AI 无关。
- 本地生成的 `state.json`（窗口位置/主题）与 `cache.json`（脱敏后的百分比与重置时间戳）均已被 `.gitignore` 忽略，不含任何 token、API Key 或邮箱。
- 无任何遥测、统计或第三方上传行为。异常信息仅记录到本地 `widget.log`。

## License

[MIT](./LICENSE)
