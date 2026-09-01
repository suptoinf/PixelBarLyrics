# PixelBar Lyrics（蓝牙版）

让 Windows 版 QQ 音乐播放时，把逐行歌词同步到花再 Halo PixelBar 的屏幕。

## 原理

手机音乐软件的“车载蓝牙歌词”会把当前歌词行写入 AVRCP 的 `TITLE` 元数据。PixelBar Lyrics 读取 QQ 音乐发布到 Windows 的系统媒体会话，匹配同步歌词，再创建一个音量为零的本地媒体会话，把当前歌词行持续发布为 `TITLE`。音频仍由 QQ 音乐直接播放，程序不录音、不转码，也不读取 QQ 账号或 Cookie。

## 使用方法

1. 在 Windows 设置中通过蓝牙配对并连接“花再 Halo PixelBar”，将它设为音频输出。
2. 初次使用时，先在手机 EDIFIER Connect 中打开 PixelBar 的“音乐可视化”。该设置通常会保存在音响内。
3. 双击 `PixelBarLyrics.exe`，再打开 QQ 音乐播放歌曲。
4. 若歌词略快或略慢，在程序内调整“歌词偏移”。

关闭主窗口后，程序会隐藏到系统托盘并继续同步歌词。单击托盘图标可恢复窗口；右击托盘图标并选择“关闭程序”才会完全退出。

如果屏幕没有变化，请依次检查：

- PixelBar 当前处于蓝牙输入模式（白色输入指示灯）；
- Windows 的音频输出是 PixelBar；
- EDIFIER Connect 的“音乐可视化”已经开启；
- QQ 音乐确实在播放，且 Windows 媒体面板能看到当前歌名；
- 点击程序中的“测试音响显示”，等待 1–2 秒。

## 系统要求

- Windows 10 2004 或更高版本 / Windows 11，64 位；
- QQ 音乐 Windows 客户端支持系统媒体会话；
- Halo PixelBar 已通过 Windows 蓝牙连接。

## 歌词与隐私

歌词按歌名、歌手和时长从 QQ 音乐歌词接口匹配，失败时回退 LRCLIB，并在 `%LOCALAPPDATA%\PixelBarLyrics\lyrics` 缓存 30 天。除匹配歌词所需的歌名、歌手和时长外，不会发送其他本地信息。歌词及接口归相应服务提供方所有，请遵守其服务条款。

## 从源码运行

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\run.ps1
```

运行测试：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

构建独立运行目录：

```powershell
.\build.ps1
```

## 说明

这是独立的社区工具，与漫步者、花再或腾讯不存在隶属、合作或背书关系。“QQ 音乐”“Halo PixelBar”等名称及商标归各自权利人所有。
