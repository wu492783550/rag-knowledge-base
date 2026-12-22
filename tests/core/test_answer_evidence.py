import json

import pytest

from rag_core.answers import (
    completion_body,
    evidence_budget,
    normalize_cjk_spacing,
    parse_completion,
    reflection_body,
    select_evidence,
)
from rag_core.chunking import tokenizer


def test_knowledge_and_customer_roles_apply_to_draft_and_review():
    for customer_service in (False, True):
        draft = completion_body('操作规程', [], 128, customer_service=customer_service)
        review = reflection_body('操作规程', [], None, 128, customer_service=customer_service)
        instruction = draft['messages'][0]['content']
        assert ('品牌资深客服' in instruction) == customer_service
        assert ('企业知识库助手' in instruction) != customer_service
        assert review['messages'][0]['content'].startswith(instruction)


def test_context_budget_reaches_relevant_passage_and_preserves_original_text():
    document = ('员工休假规定。' * 600) + '住宿报销上限是“五百元”。'
    other = '"差旅条例"\n' * 100
    selected = select_evidence('住宿报销上限', [('a', document), ('b', document), ('c', other)], 128)
    assert [key for key, _ in selected] == ['a', 'c']
    items = [item for _, item in selected]
    assert '住宿报销上限' in items[0]['text']
    assert items[0]['text'] in document and items[1]['text'] in other
    assert len(tokenizer().encode_ordinary(json.dumps(items, ensure_ascii=False))) <= 128


def test_evidence_budget_reserves_question_instructions_and_output_tokens():
    question = '住宿报销标准？' * 20
    context_limit = 2048
    assert evidence_budget(question, 2048, 650, 128, True) == 0
    budget = evidence_budget(question, 2048, context_limit, 128, True)
    assert 0 < budget < context_limit - 128
    selected = select_evidence(question, [('a', '住宿标准是五百元。' * 500)], budget)
    body = completion_body(question, [item for _, item in selected], 128, True)
    prompt_size = sum(len(tokenizer().encode_ordinary(message['content'])) for message in body['messages'])
    assert prompt_size + body['max_tokens'] <= context_limit


def test_lower_ranked_sources_reach_context_within_serialized_budget():
    passages = [(f'source-{rank}', f'设备 {rank} 的校准值为 {rank * 11}。') for rank in range(1, 11)]
    question = '设备 6 和设备 8 的校准值分别是多少？'
    selected = dict(select_evidence(question, passages, 512))
    for rank in (6, 8):
        assert selected[f'source-{rank}']['text'] == passages[rank - 1][1]
    assert len(tokenizer().encode_ordinary(json.dumps(list(selected.values()), ensure_ascii=False))) <= 512


def test_evidence_window_finds_ocr_spaced_cjk_terms():
    question = '\u91c7\u8d2d\u6587\u4ef6\u83b7\u53d6\u65b9\u5f0f'
    passage = ('unrelated text ' * 900) + (
        '\u91c7 \u8d2d \u6587 \u4ef6 \u83b7 \u53d6 \u65b9 \u5f0f\uff1a'
        '\u4ece\u533b\u9662\u91c7\u8d2d\u5e73\u53f0\u4e0b\u8f7d\u8c08\u5224\u6587\u4ef6\u3002')

    selected = select_evidence(question, [('source', passage)], 128)

    assert selected
    assert question in normalize_cjk_spacing(selected[0][1]['text'])


def test_long_ranked_passages_use_excerpt_budget_for_later_sources():
    passages = [(rank, f'记录 {rank}：' + '测量步骤及取样要求。' * 80 + f'有效期 {rank} 天。')
                for rank in range(1, 11)]
    selected = select_evidence('有效期', passages, 512)
    assert [key for key, _ in selected] == list(range(1, 11))
    assert all(item['text'] in dict(passages)[key] for key, item in selected)
    assert len(tokenizer().encode_ordinary(json.dumps([item for _, item in selected], ensure_ascii=False))) <= 512


def test_matching_qa_keeps_the_whole_answer_when_the_chunk_needs_trimming():
    question = '发什么快递？'
    pair = 'Q: 发什么快递？\n\nA: 默认发圆通、中通或韵达。指定快递请在订单中备注。'
    passage = ('快递安排会受到收货地址影响。' * 150) + '\n\n' + pair
    other = '快递发出后可以查看订单。' * 100
    selected = select_evidence(question, [('policy', passage), ('other', other)], 128)

    assert selected[0][1]['text'] == pair
    assert len(tokenizer().encode_ordinary(json.dumps([item for _, item in selected], ensure_ascii=False))) <= 128


def test_exact_qa_keeps_a_slot_and_budget_when_ranked_below_other_passages():
    question = '发什么快递？'
    pair = 'Q: 发什么快递？\n\nA: 默认发圆通、中通或韵达。指定快递请在订单中备注。'
    candidates = [(index, f'第 {index} 节\n' + '发货规则由各门店制定。' * 50) for index in range(6)]
    selected = select_evidence(question, [*candidates, ('faq', pair)], 100)

    assert selected[0] == ('faq', {'id': '1', 'text': pair})
    assert sum(item['text'] == pair for _, item in selected) == 1
    assert len(tokenizer().encode_ordinary(json.dumps([item for _, item in selected], ensure_ascii=False))) <= 100


def test_exact_qa_preserves_the_stock_policy_and_customer_option_when_they_fit():
    question = '这件衣服有货吗？'
    section = ('4.1 库存咨询\n\nQ: 这件衣服有货吗？\n\nA: 您看中的这款目前是有货的。\n\n'
               'Q: 什么时候补货？\n\nA: 可关注商品链接，补货后有提醒。\n\n'
               '⚠ 提示：库存会实时变化，回答前核查真实库存。')
    passage = section + '\n\n4.2 发货时间\n' + '当天发货。' * 500
    selected = select_evidence(question, [('stock', passage), ('other', '其他政策。')], 400)
    assert selected[0] == ('stock', {'id': '1', 'text': section})
    assert [key for key, _ in selected] == ['stock', 'other']


def test_repeated_conclusions_appear_once_with_their_supporting_citations():
    response = {'status': 'answered', 'claims': [
        {'text': '退货需在七天内申请。', 'evidence_ids': ['2']},
        {'text': '定制商品除外。', 'evidence_ids': ['3']},
        {'text': '退货需在七天内申请。', 'evidence_ids': ['1', '2']},
    ]}
    answer, _ = parse_completion(
        {'choices': [{'message': {'content': json.dumps(response)}}]}, {'1', '2', '3'})

    assert answer.numbered_text() == (
        '退货需在七天内申请。 [1][2]\n定制商品除外。 [3]', {'2': 1, '1': 2, '3': 3},
    )


@pytest.mark.parametrize('missing_information', ['资料未说明退货运费由谁承担。', ['资料未说明退货运费由谁承担。']])
def test_partial_answer_keeps_the_supported_claims_before_the_missing_information(missing_information):
    body = {'status': 'answered', 'claims': [
        {'text': '普通商品须在签收后七天内申请退货。', 'evidence_ids': ['2', '1']},
    ], 'missing_information': missing_information}
    answer, _ = parse_completion(
        {'choices': [{'message': {'content': json.dumps(body)}}]}, {'1', '2'})

    assert answer.numbered_text() == (
        '普通商品须在签收后七天内申请退货。 [1][2]\n资料未说明退货运费由谁承担。', {'2': 1, '1': 2},
    )


def test_missing_information_cannot_insert_its_own_citation():
    body = {'status': 'answered', 'claims': [
        {'text': '普通商品支持退货。', 'evidence_ids': ['1']},
    ], 'missing_information': '资料未说明退货运费由谁承担。[1]'}

    with pytest.raises(ValueError, match='invalid_answer_citations'):
        parse_completion({'choices': [{'message': {'content': json.dumps(body)}}]}, {'1'})


def test_no_evidence_can_explain_the_specific_gap_without_citations():
    reply = '我这边暂时没查到休闲服的在售信息。'
    body = {'status': 'no_evidence', 'claims': [], 'missing_information': reply,
            'follow_up_query': '休闲服 商品目录'}
    answer, _ = parse_completion({'choices': [{'message': {'content': json.dumps(body)}}]}, {'1'})
    assert answer.numbered_text() == (reply, {})
    assert answer.follow_up_query == '休闲服 商品目录'


def test_blank_follow_up_is_equivalent_to_an_omitted_follow_up():
    body = {'status': 'answered', 'claims': [{'text': '可以从订单详情申请。', 'evidence_ids': ['1']}],
            'follow_up_query': ''}
    answer, _ = parse_completion({'choices': [{'message': {'content': json.dumps(body)}}]}, {'1'})
    assert answer.follow_up_query is None


def test_multi_question_answer_keeps_unconfirmed_items_in_question_order():
    body = {'status': 'answered', 'layout': 'list', 'claims': [
        {'unconfirmed': '暂时无法确认退货运费由谁承担。'},
        {'text': '在订单详情中申请退货。', 'evidence_ids': ['2']},
        {'text': '在订单详情中申请退货。', 'evidence_ids': ['1']},
        {'unconfirmed': '暂时无法确认退款何时到账。'},
    ]}
    answer, _ = parse_completion({'choices': [{'message': {'content': json.dumps(body)}}]}, {'1', '2'})
    assert answer.numbered_text() == (
        '- 暂时无法确认退货运费由谁承担。\n- 在订单详情中申请退货。 [1][2]\n- 暂时无法确认退款何时到账。',
        {'2': 1, '1': 2},
    )


def test_short_answer_combines_cited_sentences_in_one_paragraph():
    body = {'status': 'answered', 'layout': 'paragraph', 'claims': [
        {'text': '可以退货。', 'evidence_ids': ['1']},
        {'text': '请在签收后七天内提交申请。', 'evidence_ids': ['2']},
    ]}
    answer, _ = parse_completion({'choices': [{'message': {'content': json.dumps(body)}}]}, {'1', '2'})
    assert answer.numbered_text()[0] == '可以退货。 [1] 请在签收后七天内提交申请。 [2]'


@pytest.mark.parametrize(('claims', 'error'), [
    ([{'unconfirmed': '无法确认。'}], 'invalid_claim_count'),
    ([{'text': '可以申请。', 'evidence_ids': ['1']},
      {'unconfirmed': '暂时无法确认费用。[1]'}], 'invalid_answer_citations'),
])
def test_unconfirmed_items_cannot_supply_a_conclusion_or_citation(claims, error):
    body = {'status': 'answered', 'claims': claims}
    with pytest.raises(ValueError, match=error):
        parse_completion({'choices': [{'message': {'content': json.dumps(body)}}]}, {'1'})
