from __future__ import annotations
"""
tests/host_agent/run_graph_10_invoke_main.py
直接运行脚本: python tests/host_agent/run_graph_10_invoke_main.py
不需要pytest命令行，if __name__ == "__main__"入口；

功能：循环10次原生graph.ainvoke，模拟10条SECTION_READY事件；
    轮次1‑5：insight 5个固定章节，单边输入，无配对，不会调用LLM；
    轮次6‑10：media 5个固定章节，逐个补齐配对；
        6‑9：触发LLM生成host裁决，但任务未全部闭环，不执行save_judgements，裁决仅内存；
        10：补齐最后一章，5章节全部Host研判闭环，触发原生save_judgements，真实写磁盘judgements.json。
"""



import asyncio
from typing import Dict, Any, List

# ====================== 项目内部import（已修复：移除不存在的SECTION_KEY常量） ======================
from engines.host_agent.graph import build_graph
from engines.host_agent.section_pair_store import SectionPairStore
from engines.host_agent.state import HostState
from engines.host_agent.section_judge import HostSectionJudge
from engines.contracts.section_definitions import SECTION_DEFINITIONS


def get_all_fixed_section_keys() -> List[str]:
    """
    从全局SECTION_DEFINITIONS字典提取全部5个固定章节key
    替代原来不存在的 SECTION_KEY_* 常量；和业务源码唯一数据源保持一致
    """
    return list(SECTION_DEFINITIONS.keys())


def make_section_ready_payload(
    task_id: str,
    source: str,
    section_key: str,
    body: str
) -> Dict[str, Any]:
    """
    构造SECTION_READY原始事件payload，字段完全对齐上游BaseSectionSummaryNode输出；
    正常业务模拟文本，无任何mock。
    """
    return {
        "task_id": task_id,
        "source": source,
        "section_key": section_key,
        "body": body
    }


def build_invoke_state(
    persist_state: Dict[str, Any],
    current_event_payload: Dict[str, Any]
) -> HostState:
    """
    组装每一轮graph调用的快照；
    persist_state：复刻Listener._host_states持久字段：task_id / section_pair_store / judgements
    瞬时字段 discussion_events、section_judgement 每轮重置。
    """
    return {
        **persist_state,
        "event_payload": current_event_payload,
        "discussion_events": [],
        "section_judgement": None
    }


async def run_10_times_graph_native():
    """
    核心主逻辑：原生10次调用graph.ainvoke；
    不mock LLM、不mock磁盘；全部业务逻辑走仓库原生实现。
    """
    task_id = "task_graph_main_10_001"
    # 从源码唯一数据源提取5个章节key，不再硬编码常量
    sec_keys: List[str] = get_all_fixed_section_keys()
    assert len(sec_keys) == 5, f"固定报告章节必须等于5个，实际拿到:{len(sec_keys)}个, keys={sec_keys}"

    # 原生构造graph，传入真实HostSectionJudge，会真实调用LLM
    real_judge = HostSectionJudge()
    compiled_graph = build_graph(section_judge=real_judge)

    # 构造10条SECTION_READY模拟payload
    invoke_payloads: List[Dict[str, Any]] = []
    # 1‑5 insight 单边
    for idx, sk in enumerate(sec_keys):
        payload = make_section_ready_payload(
            task_id=task_id,
            source="insight",
            section_key=sk,
            body=(
                f"【私域UGC证据摘要】章节:{sk}，收集微博、抖音、小红书用户讨论样本；"
                f"提取用户观点、情绪表达、相关话题标签；轮次={idx+1}"
            )
        )
        invoke_payloads.append(payload)

    # 6‑10 media补齐配对
    for idx, sk in enumerate(sec_keys):
        round_num = idx + 6
        payload = make_section_ready_payload(
            task_id=task_id,
            source="media",
            section_key=sk,
            body=(
                f"【公域媒体报道摘要】章节:{sk}，抓取主流新闻媒体、官方通报网页内容；"
                f"梳理报道时间线、媒体立场、引用事实材料；轮次={round_num}"
            )
        )
        invoke_payloads.append(payload)

    assert len(invoke_payloads) == 10, "必须构造10次事件"

    # 初始化跨轮持久状态，复刻SectionReadyListener._host_states
    persist_state: HostState = {
        "task_id": task_id,
        "section_pair_store": SectionPairStore(),
        "judgements": []
    }

    round_records: List[Dict[str, Any]] = []

    print("=" * 80)
    print(f"开始执行【原生10轮graph.ainvoke】")
    print(f"已加载固定报告章节列表：{sec_keys}")
    print("第6轮起会真实调用LLM，请等待模型返回...")
    print("=" * 80)

    for round_idx, event_payload in enumerate(invoke_payloads, start=1):
        print(f"\n---------- 轮次 {round_idx}/10 | source={event_payload['source']:<8} | section={event_payload['section_key']} ----------")

        invoke_state = build_invoke_state(
            persist_state=persist_state,
            current_event_payload=event_payload
        )

        # ✅直接调用原生编译graph，内部节点全部原生执行；generate节点真实调用LLM
        updated_state: HostState = await compiled_graph.ainvoke(invoke_state)

        disc_events = updated_state["discussion_events"]
        agent_events = [e for e in disc_events if e.source in ("insight", "media")]
        host_events = [e for e in disc_events if e.source == "host"]
        store = updated_state["section_pair_store"]
        judgements_list = updated_state["judgements"]

        rec = {
            "round": round_idx,
            "source": event_payload["source"],
            "section_key": event_payload["section_key"],
            "agent_cnt": len(agent_events),
            "host_cnt": len(host_events),
            "judge_total": len(judgements_list),
            "has_ready_pair": store.has_ready_pair(),
            "all_sections_done": store.all_sections_judged(),
            "host_secs": [e.section_key for e in host_events]
        }
        round_records.append(rec)

        print(f"agent事件:{rec['agent_cnt']} | host事件:{rec['host_cnt']} | 累计judgements:{rec['judge_total']}")
        print(f"has_ready_pair={rec['has_ready_pair']!s} | all_sections_done={rec['all_sections_done']!s}")
        if host_events:
            print(f"本轮host研判章节: {rec['host_secs']}")

        # ✅复刻Listener回写逻辑：只持久3个字段，丢弃全部瞬时字段
        persist_state = {
            "task_id": task_id,
            "section_pair_store": updated_state["section_pair_store"],
            "judgements": updated_state["judgements"]
        }

    # ====================== 脚本内置断言校验 ======================
    print("\n" + "="*80)
    print("10轮全部执行完毕，开始执行内部断言校验")
    print("="*80)

    # 1‑5轮 insight单边校验
    for rec in round_records[0:5]:
        if rec["host_cnt"] != 0:
            raise AssertionError(f"轮次{rec['round']} insight单边，不允许产出host事件，实际host_cnt={rec['host_cnt']}")
        if rec["judge_total"] != 0:
            raise AssertionError(f"轮次{rec['round']} 无host裁决，judgements必须为空，实际={rec['judge_total']}")
        if rec["has_ready_pair"] is True:
            raise AssertionError(f"轮次{rec['round']} 单边输入，has_ready_pair应当False")

    # 6‑9轮 media补齐，未全部闭环
    for offset, rec in enumerate(round_records[5:9], start=6):
        expect_judge = offset - 5
        if rec["host_cnt"] != 1:
            raise AssertionError(f"轮次{rec['round']} media补齐配对，host_cnt预期1，实际={rec['host_cnt']}")
        if rec["judge_total"] != expect_judge:
            raise AssertionError(f"轮次{rec['round']} 累计judge预期{expect_judge}，实际={rec['judge_total']}")
        if rec["all_sections_done"] is True:
            raise AssertionError(f"轮次{rec['round']} 任务未全部章节闭环，all_sections_done应当False")

    # 第10轮：全部闭环
    round10 = round_records[9]
    if round10["host_cnt"] != 1:
        raise AssertionError(f"第10轮host_cnt预期1，实际={round10['host_cnt']}")
    if round10["judge_total"] != 5:
        raise AssertionError(f"第10轮judgements总数预期5，实际={round10['judge_total']}")
    if round10["all_sections_done"] is not True:
        raise AssertionError(
            "第10轮全部章节mark完成，all_sections_done必须返回True！"
            "请检查SectionPairStore.all_sections_judged实现：必须校验全部5个固定章节都mark_judged。"
        )

    total_host = sum(r["host_cnt"] for r in round_records)
    if total_host != 5:
        raise AssertionError(f"全局host事件总数预期=5，实际={total_host}")

    print(f"\n✅✅✅ 全部断言校验通过！总host事件={total_host}，最终judgements数量={round10['judge_total']}")
    print("⚠️第10轮已经原生执行save_judgements，请前往项目输出目录查看judgements.json磁盘产物！")

    # 打印复盘表格
    print("\n========== 每轮完整复盘汇总 ==========")
    for r in round_records:
        print(
            f"轮{r['round']:2d} | src={r['source']:<7} | sec={r['section_key']:<28} "
            f"host={r['host_cnt']} | judgements={r['judge_total']} | "
            f"ready={r['has_ready_pair']!s:5} | all_done={r['all_sections_done']!s:5}"
        )


if __name__ == "__main__":
    """
    直接运行入口，无需pytest
    运行命令（项目根目录）：
        python tests/host_agent/run_graph_10_invoke_main.py

    注意：
    1. 需要把项目根目录加入PYTHONPATH，保证import引擎模块正常；
    2. 第6轮开始会真实调用LLM，模型配置、网络、密钥必须正常；
    3. 第10轮结束会真实落盘judgements.json。
    """
    # Windows兼容：避免asyncio默认策略警告；linux/mac执行无影响
    try:
        import asyncio
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    except Exception:
        pass

    asyncio.run(run_10_times_graph_native())