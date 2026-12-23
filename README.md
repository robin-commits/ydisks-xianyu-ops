# Ydisks 闲鱼运营定制版

基于 Ydisks Xianyu Helper v1.1.0，当前源码构建版本为 `1.1.0+item-copy.98`。定制内容包含跨账号商品和发货规则同步、在售与下架商品管理、选品和热度历史、仪表盘与退款统计。选品榜按每页十件展示全部符合条件的商品，「分享导入」固定在页面标题旁。手机底栏提供概览、聊天、选品、模板、规则和更多，账号与订单从更多进入。各实例的登录、商品和订单由部署环境保存。

`overrides/` 收录定制或新增的源文件，沿用上游工程路径。`prepare.py` 取出上游固定提交 `d217a9734368ece7d17b5cbfab75f8e4c17d0903` 并应用这些文件，生成可编译的完整源码树。[上游项目](https://github.com/Christ9038/Ydisks-Xianyu-Helper)

## 源码与业务数据

仓库保留账号管理、发货模板、自动化规则和历史查询的功能代码。安装到新环境后，需自行绑定账号、配置模板和规则。源码包不含原实例的登录凭据、业务配置、商品、订单、聊天或采集记录。测试文件使用模拟数据。

请将运行目录、数据库和导出的配置文件放在仓库之外。提交前用 `git diff --cached --name-only` 检查待上传的文件，尤其注意已经被 Git 跟踪的文件。

## 百度网盘业务备份

[独立备份服务与恢复说明](overrides/packaging/business-backup/README.md) 包含导出、打包、网盘上传、读回验证、定时轮换和离线测试。默认每天北京时间 03:00 备份，保留最近 7 份验证通过的免密 ZIP。使用前需具备已授权的百度网盘发货服务，备份目录请勿分享。

功能验证通过后按[源码同步流程](AGENTS.md)检查暂存文件，再同步到 GitHub。提交前可运行 `python3 -B tools/check_source.py` 检查敏感信息和备份组件的文件清单。

## 当前源码中的选品功能

- 采集任务按账号顺序轮换，同一任务使用同一个账号。采集与定时复查分别记录进度。
- 每轮从首页、最多三个卖家主页及其商品关联页发现商品。三类来源初始分配为首页 20%、卖家主页 45%、关联商品 35%，后续按近期实读详情的入榜率调整。已核实的付款记录用于选择相关方向。
- 热度榜只显示本轮新增的合格虚拟商品，要求在售、固定价、价格在设定范围内并明确支持百度网盘交付。默认价格范围为 0.5 至 5 元。历史商品和分享导入单独保留。
- 详见[选品与商品管理说明](overrides/docs/wiki/商品管理.zh-CN.md)。

## 直接下载安装

源码提交和安装包发布相互独立。使用预编译包时，请以发布页列出的版本与说明为准。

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
GOOS=linux GOARCH=amd64 CGO_ENABLED=0 go build -ldflags '-X xianyu-go/internal/version.Version=1.1.0+item-copy.98' -o dist/xianyu-server ./cmd/server
GOOS=linux GOARCH=amd64 CGO_ENABLED=0 go build -o dist/selection-read ./cmd/selection-read
python3 -m unittest discover -s packaging/selection
```

已有该固定提交的上游 Git 副本时，可执行 `python3 prepare.py ../ydisks-build --upstream /path/to/Ydisks-Xianyu-Helper` 离线组装源码。完整源码树中的 README.zh-CN.md 提供基础服务的部署说明。`packaging/selection/` 包含选品服务及 systemd 单元。

## 许可

上游署名及 Apache 2.0 许可证见 [NOTICE](NOTICE) 和 [LICENSE](LICENSE)。选品组件使用的 goofish-cli 源文件另附[署名及许可](overrides/packaging/selection/goofish_cli/)。
