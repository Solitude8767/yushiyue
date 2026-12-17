# 羽时约 · YuShiYue

Windows 本地羽毛球场地预约助手。使用桌面窗口配置任务，由本机 Python 后端处理等待、查询、场地筛选、提交和日志。仓库为私有；只在本人有权使用且平台允许的场景使用。

**v6.0.0 历史基线** · 可追溯原版本，不建议作为无人值守稳定版。此标签保留旧版本的证书检查；后续 v7 将移除版权保护和机器绑定，不影响此快照。

## 现有功能

- PyWebView 桌面窗口、深浅主题、托盘入口、首页本地视频。
- 副馆 A、主馆 Y、古镇口 G；15 个可选时段，08:00 启动，预约目标为启动日期次日。
- 输入 wxkey 或对应完整链接，支持手动检查；每个时段独立任务，可停止、查看运行日志。
- 各场馆单独选择场地、配置优先顺序；超时、轮询和等待参数保存到程序旁的 reserve_settings.json。
- 历史版使用本地证书和机器码校验。仓库不含任何个人证书、机器码、签发私钥或真实预约记录。

## 运行 v6

1. 从本仓库 v6.0.0 Release 下载客户端包，解压到有写入权限的独立文件夹。保留 exe 同目录下的 ui_dist、图标和备用页面。需要 Windows x64 和 WebView2 运行时。
2. 使用已经合法签发且适用于本机的 license.cert。若无相应证书，不要把他人的证书或密钥放入目录。历史授权工具只留作版本归档。
3. 打开羽时约.exe → 预定场地，先核对目标日、时段、数量和场地，再决定是否执行。v6 超过启动时间会立即执行，不能用真实账号尝试演练。
4. 在「任务列表」查看线程状态，在「查看运行日志」确认实际结果。finished 不等于订单成功；请求超时后先查看官方订单再处理。

## 本地开发（Windows PowerShell）

建议在独立虚拟环境中使用 Python 3.14，保留系统的 tkinter；版本兼容性详见审查记录。若 py 未配置，使用 python.exe 的绝对路径。

```powershell
git clone https://github.com/Solitude8767/yushiyue.git
cd yushiyue
git switch --detach v6.0.0
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements_web.txt
.\.venv\Scripts\python.exe launcher.py
```

源代码依赖清单来自历史版本，未锁版本。运行 build_exe.bat 可以在 Windows 重建旧版；该脚本会把多个工具放到同一个 dist，且不检查每步失败，请只在干净目录运行。不要把整个 dist、源代码目录或签发工具作为客户端直接转发。

## 目录

| 路径 | 作用 |
|---|---|
| launcher.py | Windows 桌面入口、任务管理 UI、WebView 桥接与托盘 |
| reserve_web_app.py | Flask 服务、任务线程、场地解析和预约流程 |
| ui_dist/ | 已构建预约页、样式、脚本和视频；没有对应前端源工程 |
| reservation_ui.html | 主页面缺失时的备用界面 |
| machine_code_tool.py、license_guard.py、license_tool.py | 历史设备标识、验签及签发工具源码 |
| license_public_key.pem | 历史公钥，不是签发私钥 |
| build_exe.bat、requirements_web.txt | 打包脚本和 Python 依赖 |
| tools/v6/ | 隔离回归驱动、卡片显示检查、模拟测试结果 |
| docs/ | [历史使用手册](docs/v6-original.md)、[详细审查与改进建议](docs/v6-review.md) |

## 离线复核

在项目目录外指定临时目录。测试仅使用模拟凭据和内存请求，不运行真实 EXE 或下单。Node 检查用模拟 DOM，不替代 WebView 真机验收。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 tools/v6/review_offline.py . --scratch $env:TEMP
node tools/v6/shell_view_check.cjs .
```

原版本的 24 项定向测试里，10 项基线符合，14 项与建议验收标准存在差距。脚本返回 1 表示发现差距，具体预期和实测见 [full.jsonl](tools/v6/full.jsonl)。这是问题导向的回归集，不代表真实预约成功率。

## 使用限制与隐私

旧版遇到非目标时段空闲可能提前终止；提交读超时后可能切换到另一块场地；停止后任务卡可能先于线程退出而消失。托盘仅在图标可见且可恢复时使用。远端历史配置使用 HTTP，日志可能含异常原文。请勿提交真实凭据或在不安全的传输环境中使用。仓库仅用于保留基线，真实服务现行接口和可用性未经本次验证。

**归档策略**：源代码、资源及测试记录由 Git 跟踪；干净的历史客户端作为 Release 附件交付。构建缓存、旧同名项目、个人设置、日志、私钥、机器码和证书均排除。运行时操作不需要访问 GitHub。

