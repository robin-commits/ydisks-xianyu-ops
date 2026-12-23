# 业务备份到百度网盘

这是单独部署的 Linux 服务。每天北京时间 03:00 生成一个**免密 ZIP**，写入当前绑定网盘根目录的 `Ydisks业务备份` 文件夹。默认保留最近 7 份已验证备份。资料包含业务聊天和发货链接，请勿公开分享该目录。

## 导出与轮换

- `exporter.py` 在禁网环境中打开两个只读 SQLite 连接，分别读取一致的快照。导出范围由 [scope.py](scope.py) 逐表逐字段定义。保留模板、动作、商品、订单、退款、聊天和选品历史的关联引用。排除登录凭据表、网盘授权、系统配置、原始接口报文、收货电话和地址字段。自由文本中检测到的疑似凭据会被过滤。
- `archivecheck.py` 在内存中解压和检查内容、表结构、记录数和 SQLite 完整性。包内含 `Ydisks.sqlite`、模板和规则的 JSON 副本、恢复说明和摘要清单。图片和网盘中的原始资源文件不随业务数据一起导出。
- `drive.py` 使用独立服务用户上传。在首次运行时记录目标目录标识，以后核对标识和分享状态。上传后读回完整文件，比对 SHA-256。校验成功后才轮换超出 7 份的旧文件，删除前再次核对文件标识、大小和内容。未登记的文件不会被清理。上传失败时系统会重试，网盘授权过期时需要重新授权。

## 依赖与目录

服务器需要 systemd、Python 3.11 或更高版本，且 Python 的 SQLite 连接支持 `serialize` 和 `deserialize`。安装前确认以下集成已经存在。

| 用途 | 默认位置和依赖 |
| --- | --- |
| 运营库和选品库 | `/opt/ydisks-xianyu-helper/state/data/` 下的 `xianyu_data.db` 和 `selection.sqlite`，业务用户有读取权限 |
| 网盘上传 | 已授权的百度网盘发货服务，位于 `/opt/ydisks-baidu-delivery/`。其 `worker` 模块提供 `api`、`ORIGIN`、`CATALOG_ROOT` 和 `BASE`，授权信息由原服务在服务器本地维护 |
| 独立服务用户 | 导出使用 `ydisks-xianyu-helper`，上传使用 `ydisks-share`。上传用户需要同名用户组 |
| 网盘目标 | 预先建立未分享的 `/Ydisks业务备份`，与发货资料分开 |

本组件依赖已有的网盘发货服务，仓库不附带该服务的实例环境和授权。安装脚本会启动一次真实导出和上传，适用于业务库已有数据的实例。关键业务表为空时导出会停止，以免误用空库轮换现有备份。

## 离线测试与打包

在本目录运行，使用测试数据和模拟网盘，不连接真实服务。请保留 Python 的断言检查。打包时使用一个新目录。

```sh
python3 -B test_zip.py
python3 -B test_disk.py
python3 -B test_idle.py
out=$(mktemp -d)
python3 -B pack.py export --out "$out"
python3 -B pack.py upload --out "$out"
tar -tzf "$out/export.tar.gz"
tar -tzf "$out/upload.tar.gz"
```

## 安装及验收

1. 通过已验证主机身份的连接，把两个包放入服务器私有临时目录，核对传输前后的 SHA-256。在两个不同的空目录分别解包。
2. 在导出包目录以管理员身份运行 `python3 -B deploy.py`，检查首次导出的结果。程序文件安装到 `/opt/ydisks-business-backup`，最近一次本机导出保存在 `/var/lib/ydisks-business-export/latest.zip`。
3. 在上传包目录以管理员身份运行 `python3 -B install.py`。这一步会向绑定的网盘上传一份实际业务备份。确认目录和文件无误，下载 ZIP，在可信环境用导出包内的 `python3 -B archivecheck.py /path/to/downloaded.zip` 验证。
4. 首次验证通过后两小时内，在上传包目录运行 `python3 -B enable.py`。用 `systemctl list-timers ydisks-business-backup.timer` 确认下次运行时间。若错过时限，先运行 `systemctl start ydisks-business-backup.service` 并重新核验。
5. 最近成功记录位于 `/var/lib/ydisks-business-backup/success.json`。用 `journalctl -u ydisks-business-export.service -u ydisks-business-backup.service` 查看运行记录。要暂停后续备份，运行 `systemctl disable --now ydisks-business-backup.timer`。

## 恢复

选择故障前最近的一份 ZIP，校验后解压。先在隔离环境部署兼容版本并暂停自动化，重新绑定账号。按 [恢复说明](恢复说明.txt) 将业务表映射导入，保留或重建 ID 关联，核对已完成订单、执行记录和发货模板后再逐项启用自动化。请勿用导出库覆盖运行中的任一数据库。

若新服务器未保留原有轮换清单，只有新服务器登记并核验的文件会参与自动清理。
