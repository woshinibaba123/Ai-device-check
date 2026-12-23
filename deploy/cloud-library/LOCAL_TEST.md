# 本机接口联调

在项目根目录执行：

```sh
python3 scripts/start_local_cloud_library.py
```

服务仅监听本机 `http://127.0.0.1:8848`，无需 Docker。按 Ctrl+C 停止，重新启动会复用数据库和令牌。端口被占用时启动失败，不会终止已有服务；可用 `--port 8849` 启动另一份独立数据服务。

数据和随机生成的测试令牌保存在 `.runtime/local-cloud-library/8848/`：

- `library.sqlite3`：用例、脚本及发布历史。
- `credentials.json`：`read_token` 和 `write_token`，文件权限为 0600。
- `client-backup/`：首次联调时保存的已有客户端配置（如果此前存在）。

以上内容均位于 Git 忽略目录，不包含在云端部署包内。生产环境另行生成令牌。

在 DeviceCheck 的“云端脚本与用例库”填写服务地址和令牌，保存连接配置，然后发布当前脚本和用例。其他客户端只配置只读令牌并同步。界面继续使用原有“已解析用例”和“选择测试脚本”列表。

接口：

| 方法 | 路径 | 权限 |
|---|---|---|
| GET | `/health` | 无需令牌 |
| GET | `/v1/library` | 只读或发布令牌 |
| GET | `/v1/releases` | 只读或发布令牌 |
| GET | `/v1/releases/{version}` | 只读或发布令牌 |
| POST | `/v1/releases` | 发布令牌 |
| POST | `/v1/rollback` | 发布令牌 |
| GET | `/v1/memory?after={cursor}` | 只读或发布令牌 |
| POST | `/v1/memory` | 发布令牌 |

认证请求携带 `Authorization: Bearer <令牌>`。`/v1/library` 返回的 `data.suites` 是用例组，`data.presets` 是测试脚本；客户端同步后存入本地缓存供原有执行器使用。

可在 Postman 中配置 Bearer Token 测试。健康检查可直接运行：

```sh
curl http://127.0.0.1:8848/health
```

接口回归测试：

```sh
python3 -m unittest tests.cloud.test_cloud_library -q
```

本机验证通过后，再部署到服务器 `/opt/ai-testing-workspace`，配置独立持久化目录和服务器访问地址。

## 自动知识与缓存共享

知识库导航规则、视觉导航经验、执行统计和有效 AI 计划缓存会通过 `/v1/memory` 自动同步。用例和脚本仍需手动发布。

- Web 和桌面客户端启动后同步一次，测试开始前、AI 用例生成前获取更新。
- 知识或计划保存到本机后通知后台线程；后台等待两秒合并连续变更，增量上传，无需手动确认。
- 成功同步后不进行空闲轮询。网络失败按退避间隔重试，未上传数据保留本机；本机已有知识和计划继续可用。
- 服务端使用递增游标分页；重复上传相同内容不生成新版本。导航规则按更新时间合并，旧记录不会覆盖新的失效标记。多台设备应保持系统时间准确。
- 执行统计按设备编号独立存储，接收端保存在 `shared_operations` 表，不覆盖本机统计，不会因重复下载累计次数。
- 仅共享允许复用的导航、通过执行器格式校验的计划和统计。不共享 UI 原文、完成断言原文、原始事件日志、凭据、安装包、截图或临时失败缓存。导入记录不代表测试通过。
- AI 计划按源码内容、语言、执行策略等条件匹配；新缓存作用域不包含本机源码绝对路径，内容或配置不一致时不复用。旧路径相关缓存可能需要重新生成一次。
- 只读客户端只能获取；自动上传需要当前客户端配置发布令牌。不要将维护者令牌写进公共安装包。

客户端同步状态保存在 `.runtime/cloud-memory/state.json`，可通过本机 `/api/cloud-memory` 获取状态；共享库面板也显示最近同步时间、待上传数量及错误。状态与数据库都应保留，避免把已导入记录重新当成本机观察。

服务端新增 `devicecheck/cloud/cloud_memory_protocol.py`，部署包和 Docker 镜像必须同时更新。服务器 SQLite 数据库会自动创建 `memory_records` 表，原用例和发布历史保留。

新增回归测试：

```sh
python3 -m unittest tests.cloud.test_cloud_memory tests.cloud.test_cloud_library tests.ai.test_action_knowledge tests.ai.test_execution_memory tests.cases.test_excel_fast tests.cases.test_excel_ai -q
```
