# 挂机助手桌面看板前端

[安装与使用](../README.md) · [双游戏看板](../双游戏看板.cmd) · [挂机设置](../双游戏挂机.md) · [市场目录](../assets/market/README.md)

## 运行

日常使用只需要项目的 Python 虚拟环境、`requirements.txt` 中的依赖、本机 WebView2 和已经构建好的 `dist/index.html`。直接打开 HTML 没有本地数据接口。各入口均不会自动启动灰 4 收存。「双游戏看板」首次打开会启动只读观察，已有手动停止标记时保留停止状态。

- `deskrawl/dashboard.py` 负责选择新版或原来的 Tk 窗口。`--legacy` 可强制使用原版。
- `deskrawl/desktop_board.py` 通过 pywebview 嵌入单文件页面，向前端提供本地快照、显示偏好、CSV 导出和独立的确认操作。页面使用内联脚本、样式、字体和插画，日常运行无需启动 HTTP 服务。
- `deskrawl/board_data.py` 以只读方式合并账本和观察日志。`deskrawl/loot_icons.py` 从已有的进包及商店图片匹配缩略图。缩略图仅用于展示。状态过期后，界面标注最近一次记录。
- `src/model.ts` 提供日期筛选、状态、统计和收益分组。`Overview.tsx` 与 `Records.tsx` 分别负责总览和记录页。日历、菜单、图标和详情放在 `parts.tsx`。
- 快照和缩略图仅在本机窗口使用。运行偏好存入 `runtime/board-preferences.json`。导出采用含 BOM 的 UTF-8 CSV，文件生成在 `runtime/exports/`。表格导出使用已排序的所有匹配行。

## 重新构建与验证

在本目录用 Node.js 22.23 和 npm 验证过以下命令。正常打开桌面程序无需安装 Node.js。

```powershell
npm.cmd ci
npm.cmd test
npm.cmd run build
npm.cmd run test:ui
```

`build` 同时检查单文件体积并更新 [第三方许可](THIRD_PARTY_NOTICES.txt)。发布时保留 `dist/index.html` 和许可证文件。界面测试通过本机 Chrome 或 Edge 的独立无头实例运行，仅使用合成数据和模拟接口。可用 `BOARD_BROWSER` 环境变量指定浏览器可执行文件。

在项目根目录执行离线 Python 测试。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests -q
```

[双游戏总览](../docs/images/overview.png) · [双游收获](../docs/images/market.png)
