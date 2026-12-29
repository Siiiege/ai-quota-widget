# AI Quota Widget

轻量、简洁、无边框的 Windows 11 桌面悬浮小卡片，在一张卡片里平铺显示 **Codex**、**反重力（Antigravity）** 和 **智谱（GLM Coding Plan）** 的 5 小时 / 每周剩余额度与重置倒计时。

## 界面预览

| | 深色 | 浅色 |
| :--- | :---: | :---: |
| 展开 | <img src="docs/screenshots/panel-dark.png" width="316" alt="深色双列额度面板"> | <img src="docs/screenshots/panel-light.png" width="316" alt="浅色双列额度面板"> |
| 胶囊 | <img src="docs/screenshots/capsule-dark.png" width="316" alt="深色胶囊，上排为 5 小时额度，下排为周额度"> | <img src="docs/screenshots/capsule-light.png" width="316" alt="浅色胶囊，上排为 5 小时额度，下排为周额度"> |

双击标题栏可收起为胶囊，双击胶囊可恢复展开。截图中的套餐和额度均为示例。

## 特性

- **简洁精致**：Windows 11 原生圆角与柔和阴影 + Edge WebView2 高清渲染，拖动零闪烁。
- **深浅双主题**：在设置顶部切换深色 / 浅色高对比度简洁卡片，自动匹配系统边框风格。
- **双列面板**：四项服务时约 `316 × 225 px`，每项分别展示 5 小时与每周剩余额度。奇数项时最后一项占满一行。
- **迷你卡片条**：折叠后约 `316 × 48 px`，上排显示 5 小时剩余，下排显示每周剩余。悬停图标可查看名称和重置时间，只有一两项时同时显示名称。
- **丝滑无卡死**：采用本地随机端口 HTTP + 异步 Win32 API（不依赖 `pywebview` 易死锁的 `js_api`），支持 Pointer Capture 顺滑拖动与窗口置顶。
- **只读低开销**：每 5 分钟后台并发刷新（调用 `agy` 使用 `CREATE_NO_WINDOW`，不弹黑框），每 60 秒本地更新倒计时。

## 快速开始

### 方式 1：直接运行 `.exe`（推荐）

前往 [Releases](../../releases) 下载最新的 `AI-Quota-Widget.exe`，双击即可运行（需要 Windows 10/11 预装的 Edge WebView2 Runtime）。

### 方式 2：从源码运行

要求：64 位 Python 3.10+（或 [uv](https://docs.astral.sh/uv/)）。

1. 克隆仓库并运行一键安装脚本：
   ```powershell
   git clone git@github.com:Siiiege/ai-quota-widget.git
   cd ai-quota-widget
   .\setup.bat
   ```
2. 双击 `launch.vbs` 即可无黑框静默启动。

### 自行打包 `.exe`

```powershell
.\.venv\Scripts\pip install pyinstaller
.\build_exe.ps1
```

产物位于 `dist\AI-Quota-Widget.exe`。

## 数据来源（纯本地只读）

程序不会修改任何客户端配置，也不会将你的凭据写入缓存或上传到第三方服务器：

| 平台 | 读取方式 | 备注 |
| --- | --- | --- |
| **Codex** | `~/.codex/auth.json` | 401 时仅在内存尝试 refresh token（必要时回退 `~/.cc-switch/codex_oauth_auth.json`），不回写原文件 |
| **反重力（Antigravity）** | `agy usage --json` | 自动查找 `%LOCALAPPDATA%\agy\bin\agy.exe` 或 `PATH` 中的 `agy` |
| **智谱（GLM Coding Plan）** | 按优先级：`config.json` → `ZHIPU_API_KEY` → `BIGMODEL_API_KEY` → `~/.zcode/v2/provider_config.json` | 国际版（Z.ai）可在 `config.json` 中将 `zhipu_usage_url` 设为 `https://api.z.ai/api/monitor/usage/quota/limit` |

## 可选配置（`config.json`）

如需隐藏某家卡片、自定义刷新间隔或单独填写智谱 Key，可复制 `config.example.json` 为 `config.json`（与 `app.py` 或 `AI-Quota-Widget.exe` 同目录）：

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

- **拖动与折叠**：按住顶部标题栏（或迷你条空白处）拖动，关闭时自动记住位置；双击拖动区或点击折叠/展开按钮在完整卡片与迷你卡片条之间切换。
- **不占任务栏 / 系统托盘**：启动后不会占用任务栏主位；点右上角 `—` 收起到右下角系统托盘（隐藏图标区），左键托盘图标随时显示或隐藏，右键托盘图标可切换置顶或退出。
- **悬停提示**：鼠标悬停任意进度条或迷你卡片可查看精确重置倒计时与本地重置时间。
- **右上角图标**：折叠为迷你卡片条 / 立即刷新 / 设置 / 收起到托盘 / 退出。设置顶部可切换置顶（默认开启）和主题，点击即生效。
- **轻量设置**：可选择要显示的服务，并将自动刷新间隔设为 1–60 分钟；设置保存在本机 `config.json`，密钥仍从原有配置或环境变量读取。
- **开机自启**：按 `Win + R` 输入 `shell:startup`，将 `launch.vbs` 或 `AI-Quota-Widget.exe` 的快捷方式放入该目录即可。

## 隐私与免责声明

- 本项目为非官方个人效率工具，与 OpenAI、Google、智谱 AI 无关。
- 本地生成的 `state.json`（窗口位置/主题）与 `cache.json`（脱敏后的百分比与重置时间戳）均已被 `.gitignore` 忽略，不含任何 token、API Key 或邮箱。
- 无任何遥测、统计或第三方上传行为。异常信息仅记录到本地 `widget.log`。

## License

[MIT](./LICENSE)
