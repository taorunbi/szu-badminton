# 深羽有约品牌资源

主品牌：**深羽有约**；副标题：**深大羽毛球智能预约助手**；宣传语：**好场不再错过**。

青绿色圆角底、白色羽毛球、运动弧线与矢量“SZU”组成原创简洁标志。三字母使用路径，小尺寸不依赖字体。不是深圳大学官方校徽。

- `generate_brand.py`：统一路径与文案，生成SVG和Android自适应/单色图标及主题。
- `render_brand.py`：开发者用Playwright本地渲染PNG/Windows多尺寸ICO，使用Windows微软雅黑生成Android系统启动页品牌文字。普通用户不必运行。
- `mark.svg`/`mark-1024.png`：共享矢量及高清预览。
- `windows_version_info.txt`：Windows产品元数据；程序兼容文件名仍为SZU-Badminton.exe。

开发时安装Pillow、Playwright且本机有Edge后，在项目根目录运行：

```powershell
python branding/generate_brand.py
python branding/render_brand.py
```

生成后重新构建Android和Windows。Android使用标准系统启动屏，不额外引入欢迎页等待。现有包名、签名、Session存储和Windows个人数据目录保持兼容。素材在源码中提供，构建无外部图片请求。
