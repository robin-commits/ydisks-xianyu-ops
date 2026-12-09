# Ydisks 闲鱼运营定制版

基于 Ydisks Xianyu Helper v1.1.0，应用版本为 `1.1.0+item-copy.58`。定制内容包含跨账号商品和发货规则同步、在售与下架商品管理、选品和热度历史、仪表盘与退款统计。选品榜按每页十件展示全部符合条件的商品，「分享导入」固定在页面标题旁。手机底栏提供概览、聊天、选品、模板、规则和更多，账号与订单从更多进入。各实例的登录、商品和订单由部署环境保存。

`overrides/` 收录定制或新增的源文件，沿用上游工程路径。`prepare.py` 取出上游固定提交 `d217a9734368ece7d17b5cbfab75f8e4c17d0903` 并应用这些文件，生成可编译的完整源码树。[上游项目](https://github.com/Christ9038/Ydisks-Xianyu-Helper)

## 直接下载安装

在 [GitHub Releases](https://github.com/robin-commits/ydisks-xianyu-ops/releases) 下载 Linux 安装包与 SHA256SUMS。适用于全新的 Ubuntu 24.04 LTS x86_64 云服务器，安装时会联网下载依赖。首次打开后设置自己的管理员密码，并绑定自己的闲鱼账号。[完整安装步骤](release/linux/安装说明.md)

## 构建 Linux amd64 版本

在 macOS 或 Linux 上安装 Python 3、Git、tar、与上游 go.mod 兼容的 Go 工具链和 Node.js/npm。首次构建需要下载上游源码和项目依赖。目标源码目录须为新目录。

```sh
python3 prepare.py ../ydisks-build
cd ../ydisks-build/frontend
npm ci
npm run typecheck
npm run build
cd ..
mkdir -p dist
GOOS=linux GOARCH=amd64 CGO_ENABLED=0 go build -ldflags '-X xianyu-go/internal/version.Version=1.1.0+item-copy.58' -o dist/xianyu-server ./cmd/server
GOOS=linux GOARCH=amd64 CGO_ENABLED=0 go build -o dist/selection-read ./cmd/selection-read
python3 -m unittest discover -s packaging/selection
```

已有该固定提交的上游 Git 副本时，可执行 `python3 prepare.py ../ydisks-build --upstream /path/to/Ydisks-Xianyu-Helper` 离线组装源码。完整源码树中的 README.zh-CN.md 提供基础服务的部署说明。`packaging/selection/` 包含选品服务及 systemd 单元。

## 许可

上游署名及 Apache 2.0 许可证见 [NOTICE](NOTICE) 和 [LICENSE](LICENSE)。选品组件使用的 goofish-cli 源文件另附[署名及许可](overrides/packaging/selection/goofish_cli/)。
