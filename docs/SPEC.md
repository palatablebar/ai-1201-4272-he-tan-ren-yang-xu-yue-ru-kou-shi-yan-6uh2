# 河滩认养续约入口实验接口与数据契约

组织续约入口版本 → 到期窗口 → 互斥档位及拥塞回执 → 切回人工收件。同一查询固定读一个 SQLite 版本。配置表不变时，发布复用之前的模块版本；倒排只复制原有效切片并替换受影响的键。

## 业务请求

- `POST /api/route-renewal` 接受 `query`、`scope`、`limit`、`facts` 及可选 `thread`。`query` 最长 480 个字符，结果量上限 20。样本业务字段为 `agreement`, `renew_at`, `campaigns`, `maximum_notice_age`, `left_until_renewal`, `max_pilot_ratio`。
- `POST /api/releases` 接受 `command`、`expected`、`reason`、按模块传递的 `operations`、`withdrawals` 或独立 `restore`。每项变更全量替换同键记录，`{"ref":"物料标识","delete":true}` 删除原记录。相同命令重试返回原回执；以同一标识提交不同内容返回 409。
- `GET /api/status` 返回已提交的版本号、当前模块摘要和最近 15 次发布。每条查询也记录版本、请求者和结果数量。有效期及窗口为 `[starts, ends)`，时间字段按 UTC 秒处理，样本用独立重放时钟。
- 结果信用度与候选筛选属于业务规则。主要文本通道以标题、别名和原文的命中权重结合当前可见集合的逆文档频率打分；另一条按业务字段独立召回。秩融合对每路第 r 位累加 `权重 / (常数 + r)`，同分按记录号。窗口、权限、禁用和版本条件仍能淘汰命中项。

## 发布表字段

| 模块表 | 职责 | 字段 |
|---|---|---|
| `shore_terms` | 组合词条按业务域和有效期解析，再沿别名展开。 | `form`, `expansions`, `scope`, `priority` |
| `renewal_intakes` | 维护倒排索引，并把业务域的独立召回与词语召回做秩融合。 | `label`, `group`, `field`, `keywords`, `location_code`, `quality`, `filing_from`, `filing_until`, `organization`, `arm`, `notice_age`, `service_seats`, `bank_reach`, `active_days`, `permit_years`, `absent_signatures`, `survey_hold`, `contact_volume`, `pilot_ratio`, `review_weight`, `available_forms`, `overlapping_campaigns`, `consent_hold`, `completed_clearance`, `shared_sessions`, `median_review`, `queue_spare`, `reviewer_count`, `attachment_errors` |
| `renewal_windows` | 认养合同续约只能在窗口内进入线上申报 | `start_field`, `end_field`, `span`, `cutoff` |
| `intake_allocator` | 稳定分槽并保留一部分原线下入口流量 | `experiment`, `salt`, `epoch`, `traffic`, `variant`, `control` |
| `campaign_occupancy` | 组织占用其他试验档位时回到常规续约 | `namespace`, `reserved`, `flag` |
| `review_saturation` | 从续约回执约定时间计算审件拥塞熔断，并在试点渠道审不完、缺表或少签时转人工。 | `minimum`, `error_cap`, `max_elapsed` |
| `renewal_entry` | 按交付门槛生成业务动作，附参考数据和诊断。 | `group_cap`, `min_score` |

## 异常与恢复

单行时间区间倒置、重复业务键、已删除记录重复删或同一作用域内规则重叠时，发布回执登记原因码，保留同批其他有效变更。
通过 `restore` 指向已提交版本，系统提交一个新的发布号。撤回登记及当前的权限或禁用表继续生效，可由发布者单独调整。
查询降级统一由相同业务路径输出。无匹配时 `result` 为空，`context.decision` 返回带 `no_action` 的结论。

## 转人工分流

试点档位切回人工窗口分三种互斥原因，分别写入回执：

- `review_circuit_open`：按续约回执观测到的失败率或耗时触发的拥塞熔断。
- `review_timeout_fallback`：该组织全部在线试点渠道都超出 `max_median_review`，且仍有可受理的人工窗口时。
- `paper_intake_required`：能按时审件的试点渠道都缺表或少签，并逐条记入 `paper_intake.missing`；有完整试点渠道时只淘汰缺件项，试点不变。

未触发以上任一原因时，表齐签齐且审得过来的渠道照常走线上。转人工的回执在 `experiment.assigned_arm` 保留原试点分流，人工侧观测带 `fallback` 标记，不计入对照组样本。附件处理沿用现有收件路径。
