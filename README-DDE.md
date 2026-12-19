# 桌面图标台球 · DDE 桌面版

把 **Deepin / UOS DDE 桌面的软件图标**变成一局台球：桌面上的应用图标会保留自己的图标外观，排成球阵，白球瞄准、蓄力击球、碰撞入袋，清台后弹出成绩面板。退出后桌面保持原样——DDE 版只绘制一个覆盖主屏可用区域的窗口，**不修改 `dde-desktop.conf`，不移动、不隐藏、不删除任何桌面文件**。

本实现参考仓库根目录的 Windows 原版 [Desktop Icon Billiards](https://github.com/liuxiaogang-com/desktop-icon-billiards)（MIT）的核心玩法，使用 PyQt6 为 DDE / Linux 原生重写；Windows 版源码、构建与文档保持不变。

![DDE 桌面版实机画面：15 个真实桌面图标变成台球，白球带瞄准辅助线与蓄力球杆](docs/images/dde-desktop-game.jpg)

## 功能

- **真实桌面图标**：读取 DDE 保存的 `~/.config/deepin/dde-desktop/dde-desktop.conf` 网格布局（`SingleScreen` / `Screen_*`），按 DDE `ddplugin-canvas` 的网格公式还原图标位置；支持 4K / 200% 缩放与底部任务栏占用的可用区域。
- **真实应用图标**：解析桌面 `.desktop` 的 `Name` / `Icon`（含 `Name[zh_CN]`），从当前 DDE 图标主题与图标文件加载高清图标，渲染成带光泽的圆形台球；图标缺失时有文件和首字母回退。
- **原版玩法**：鼠标移动瞄准，按住左键蓄力（0%→100%→0% 往返，1.5 秒升满 / 1.5 秒回落），松手击球；2:1 标准球台、六个球袋、库边反弹与球球碰撞；球杆随蓄力后拉。
- **辅助线**：白色为白球首次碰撞前路线，蓝色为白球碰球/碰库后的方向，绿色为被撞图标方向；显示碰撞圈与落点，`辅助线 开/关` 按钮或 `G` 键切换。
- **球数规则**：15～45 颗。少于 15 个桌面图标时在游戏画面内复制补足；多于 45 个时优先应用/程序，其次文件，最后文件夹。
- **白球落袋**：白球入袋不计入进球数；停止后自动摆回，无法自动摆放时可点击台面空位放置。
- **计时与结算**：第一杆击出开始计时，最后一颗图标入袋停止；顶部工具栏显示用时、入袋数、击球数；清台后展示总用时、平均每颗用时、击球次数和图标数，可「再来一局」或「退出游戏」。
- **不破坏桌面**：游戏窗口直接覆盖桌面并自绘壁纸与球台，退出/崩溃都不会改动真实桌面；退出后 DDE 桌面图标和布局原样保留。
- **单实例与日志**：`QLockFile` 防止重复启动；诊断日志默认位于 `~/.cache/desktop-icon-billiards-dde/diag.log`，可用 `DIB_DDE_LOG` 覆盖。

## 环境要求

- Deepin / UOS 的 DDE 25 桌面会话（**已在 Deepin 25、DDE 25、X11、3840×2160 @200% 实测**）。
- Python 3.11+ 与 PyQt6：

```bash
# Deepin/UOS 系统包
sudo apt install python3-pyqt6

# 或 pip
python3 -m pip install --user PyQt6
```

> 当前按 X11 DDE 会话（`kwin_x11` + `dde-shell` 桌面）验证；Wayland 会话下置顶全屏覆盖层的行为未做兼容性保证。

## 运行

```bash
./run-dde.sh
```

安装到应用启动器（用户级，不写系统目录）：

```bash
./scripts/install-dde.sh
# 然后在开始菜单搜索「桌面图标台球（DDE）」
```

可选参数：

```bash
./run-dde.sh --config /path/to/dde-desktop.conf   # 指定 DDE 布局配置
./run-dde.sh --verbose                            # 终端输出诊断日志
```

## 操作

| 操作 | 效果 |
| --- | --- |
| 移动鼠标 | 调整白球瞄准方向，更新辅助线 |
| 在台面内按住左键 | 蓄力（0%→100%→0% 循环，每 1.5 秒升满或降回）；松手时仍在台面内则按当前力度击球，否则取消 |
| 点击台面空位 | 白球处于自由摆球状态时放置白球 |
| `G` | 切换辅助线开 / 关 |
| `Esc` | 立即退出，恢复 DDE 桌面（未做任何桌面修改） |
| 结算面板 `Enter` | 再来一局 |
| 工具栏「重新开始」 | 立即重置本局，不退出游戏 |
| 工具栏「退出」 | 立即退出，恢复 DDE 桌面 |

## 工作原理

1. DDE 的桌面图标由 `dde-shell` 的桌面画布插件绘制，位置记录在 `~/.config/deepin/dde-desktop/dde-desktop.conf` 的 `x_y=file:///...` 键中。
2. 本游戏用 `dde-file-manager` 的 `ddplugin-canvas` 相同公式计算网格：
   - 图标等级默认 48px（读取 `IconLevel`，缺省为 1），DDE 字号行高取 `ceil(QFontMetricsF.height())`（本机为 21）。
   - `columnCount = (W - 80) / (itemWidth + 4)`、`rowCount = (H - 80) / (itemHeight + 4)`，再均分得到 `gridWidth` / `gridHeight` 与边距。
   - 在 3840×2160 / 200% / 底部 94px Dock 的 DDE 25 会话中，逻辑可用区为 1920×1033，计算得到 `gridWidth=91`、`gridHeight=114`、`rowCount=9`，图标中心与真实桌面截图逐像素对应。
3. 启动后窗口覆盖 `primaryScreen().availableGeometry()`（不遮挡 Dock），先播放桌面图标飞入球阵的入场动画，再进入可击球状态。
4. 主屏壁纸通过 `org.deepin.dde.Appearance1` 获取并铺满窗口，再叠加暗化与球台。所有桌面图标、窗口交互、球体与辅助线都在这个 Qt 窗口内绘制；关闭窗口即恢复原桌面，不依赖任何桌面写操作。

### 回退与边界

- 若 `dde-desktop.conf` 不存在或没有可用条目，会扫描 `~/Desktop`（或 `user-dirs.dirs` 指定的桌面目录）按同一网格装填。
- 桌面图标少于 15 个时复制现有图标补足；多于 45 个时按「应用/可执行文件 → 普通文件 → 文件夹」优先取前 45 个。
- 仅主屏开局；多显示器时按 `Screen_1` / `Profile` 读取主屏布局。运行中检测到分辨率、缩放或工作区变化会安全退出，避免错位覆盖。
- `desktop://` 虚拟图标（计算机/回收站，DDE 默认不显示）不作为台球。

## 与 Windows 原版的差异

DDE 版保留并重写了桌面图标识别、进场、瞄准/蓄力、辅助线、碰撞、入袋、自由摆球、计时和结算这些核心体验，但不包含 Windows 版专有或联网功能：

- 没有全球排名/排行榜服务、自动更新检查和公告；
- 没有音效与自定义白球图片、隐藏台面（Boss Key）模式；
- 没有全局 `Ctrl+Alt+X` 热键和 Windows 的 EXE 单文件打包；退出使用窗口内按钮、`Esc` 或关闭窗口。
- 结算面板是游戏内卡片（含再来一局/退出），不生成分享图片或写入「图片」文件夹。

## 测试

```bash
# 无头逻辑测试 + Qt 离屏窗口冒烟测试
QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tests_dde -t . -v
```

测试覆盖：DDE 网格公式（含本机 4K/200% 实测参数）、`dde-desktop.conf` 多屏/回退解析、15～45 球选择与克隆、蓄力波形、击球计时、碰撞、进袋清台、白球落袋自动摆回、离屏窗口点击/结算/重开流程。在真实 DDE 会话中已用真实鼠标事件验证：蓄力约 48% 开球、击球后状态 `ready → stroke → rolling → ready`、一杆打进 2 球、`Esc` 退出后 `dde-desktop.conf` 的 MD5 不变。

## 代码结构

```text
dde_billiards/
  app.py        PyQt6 覆盖层窗口、工具栏、结算面板、鼠标/键盘交互
  layout.py     DDE 布局配置与网格公式、.desktop 解析、15～45 球选择
  physics.py    台球物理：瞄准、辅助线、碰撞、库边、入袋、自由摆球
  control.py    蓄力波形与按住/松开逻辑
  art.py        壁纸、木质库边、台呢、球袋与光泽台球绘制
  icons.py      DDE 图标主题/图标文件解析与回退
  wallpaper.py  DDE 壁纸发现（Appearance1 D-Bus / 配置 / gsettings）
  diag.py       诊断日志
tests_dde/      无头与 Qt 离屏测试
run-dde.sh      启动脚本
scripts/install-dde.sh  用户级桌面启动器安装
```

## 许可

沿用仓库 [MIT](LICENSE)。DDE 版由本分支新增，参考原版 Desktop Icon Billiards 的玩法与部分物理常量。
