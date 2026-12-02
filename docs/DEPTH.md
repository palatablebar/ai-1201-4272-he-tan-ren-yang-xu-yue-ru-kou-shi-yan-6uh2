# 规则和回归索引

## 功能模块

| 模块 | 使用者动作 | 入口 | 核心文件 | 回归测试 |
|---|---|---|---|---|
| M1 shore_terms | 组合词条按业务域和有效期解析，再沿别名展开。 | `shore_terms.service` | `src/shoreadopt/shore_terms/rewrite.py` `src/shoreadopt/shore_terms/contracts.py` | `tests/test_shore_terms.py` |
| M2 renewal_intakes | 维护倒排索引，并把业务域的独立召回与词语召回做秩融合。 | `renewal_intakes.service` | `src/shoreadopt/renewal_intakes/retrieval.py` `src/shoreadopt/renewal_intakes/contracts.py` | `tests/test_renewal_intakes.py` |
| M3 renewal_windows | 认养合同续约只能在窗口内进入线上申报 | `renewal_windows.service` | `src/shoreadopt/renewal_windows/decisions.py` `src/shoreadopt/renewal_windows/contracts.py` | `tests/test_renewal_windows.py` |
| M4 intake_allocator | 稳定分槽并保留一部分原线下入口流量 | `intake_allocator.service` | `src/shoreadopt/intake_allocator/decisions.py` `src/shoreadopt/intake_allocator/contracts.py` | `tests/test_intake_allocator.py` |
| M5 campaign_occupancy | 组织占用其他试验档位时回到常规续约 | `campaign_occupancy.service` | `src/shoreadopt/campaign_occupancy/decisions.py` `src/shoreadopt/campaign_occupancy/contracts.py` | `tests/test_campaign_occupancy.py` |
| M6 review_saturation | 从续约回执约定时间计算审件拥塞熔断，并在试点审不完、缺表或少签时转人工。 | `review_saturation.service` | `src/shoreadopt/review_saturation/decisions.py` `src/shoreadopt/review_saturation/contracts.py` | `tests/test_review_saturation.py` |
| M7 renewal_entry | 按交付门槛生成业务动作，附参考数据和诊断。 | `renewal_entry.service` | `src/shoreadopt/renewal_entry/publication.py` `src/shoreadopt/renewal_entry/contracts.py` | `tests/test_renewal_entry.py` |

## 边界回归

| 编号 | 业务边界 | 处理位置 | 测试 |
|---|---|---|---|
| TRAP-54 | 更新词条后下一次检索使用新展开。 | `src/shoreadopt/shore_terms/rewrite.py` | `tests/test_shore_terms.py::TestBusinessRules::test_replacement_drops_previous_expansion` |
| TRAP-50 | 两个召回通道用名次合并，重复候选未重复占位。 | `src/shoreadopt/renewal_intakes/retrieval.py` | `tests/test_renewal_intakes.py::TestBusinessRules::test_reciprocal_ranking` |
| TRAP-42 | 未来版本及撤回记录被排除。 | `src/shoreadopt/renewal_intakes/retrieval.py` | `tests/test_renewal_intakes.py::TestBusinessRules::test_visibility_clock` |
| TRAP-43 | 没有可交付候选时给出空动作和原因。 | `src/shoreadopt/renewal_entry/publication.py` | `tests/test_renewal_entry.py::TestBusinessRules::test_empty_decision` |
| TRAP-53 | 同条业务记录重放时其他写请求不会改写结果；重排在预期版本中确定。 | `src/shoreadopt/desk.py` | `tests/test_release_lifecycle.py::TestReleaseLifecycle::test_request_does_not_inherit_previous_candidates` |
| TRAP-26 | 两个调用方不能用同一旧版本各自推进发布。 | `src/shoreadopt/desk.py` | `tests/test_release_lifecycle.py::TestReleaseLifecycle::test_stale_revision_does_not_publish` |
| TRAP-14 | 同一批内重复业务键被一并隔离。 | `src/shoreadopt/shore_terms/service.py` | `tests/test_shore_terms.py::TestBusinessRules::test_reject_duplicate_references` |
| TRAP-23 | 档期结束端点不能排入新任务。 | `src/shoreadopt/renewal_windows/decisions.py` | `tests/test_renewal_windows.py::TestBusinessRules::test_exclusive_end` |
| TRAP-61 | 试点渠道审件超时且无人工窗口时不冒充分流，保留在线候选。 | `src/shoreadopt/review_saturation/decisions.py` | `tests/test_review_saturation.py::TestBusinessRules::test_review_timeout_does_not_fire_without_manual_window` |
| TRAP-62 | 缺表少签只淘汰缺件试点，完整试点照常走线上。 | `src/shoreadopt/review_saturation/decisions.py` | `tests/test_review_saturation.py::TestBusinessRules::test_incomplete_pilot_records_missing_paperwork` |
| TRAP-63 | 缺件转人工与拥塞熔断分属互斥原因，均记录缺什么。 | `src/shoreadopt/review_saturation/decisions.py` | `tests/test_review_saturation.py::TestBusinessRules::test_paper_requirement_is_separate_from_circuit_breaker` |
| TRAP-64 | 转人工回执保留原试点分流，人工侧样本不计入对照。 | `src/shoreadopt/journal.py` | `tests/test_release_lifecycle.py::TestReleaseLifecycle::test_fallback_receipt_keeps_original_assignment_out_of_control_sample` |
