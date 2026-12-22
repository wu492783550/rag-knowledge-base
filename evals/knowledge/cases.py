"""Frozen synthetic policy corpus and evidence labels, independent of provider outputs."""
import csv
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def corpus():
    with (HERE / 'corpus.tsv').open(encoding='utf-8') as source:
        rows = list(csv.DictReader(source, delimiter='\t'))
    for index, row in enumerate(rows):
        row.update(key=f'policy-{index + 1:02}-v1', format='md' if index % 2 else 'docx',
                   restricted=index >= 25)
        row['text'] = (f"{row['topic']}由{row['owner']}受理。自事项发生后{row['deadline']}内办理。"
                       f"申请人须提交{row['artifact']}。")
    return rows


def generate_tests(*_):
    docs = corpus()
    tests = []

    def add(question, scenario, docs, facts, subject='maintainer'):
        case_id = f'kb-{len(tests) + 1:03}'
        tests.append({'description': case_id, 'vars': {
            'case_id': case_id, 'question': question, 'scenario': scenario, 'subject': subject,
            'expected': [doc['key'] for doc in docs], 'facts': facts,
            'format': '+'.join(sorted({doc['format'] for doc in docs})) or 'none',
        }})

    for doc in docs:
        topic, alias = doc['topic'], doc['paraphrase']
        subject = 'maintainer' if doc['restricted'] else 'reader'
        add(f'{topic}由谁受理？', '直接提问', [doc], [doc['owner']], subject)
        add(f'我要{alias}，最迟多久内办理？', '同义提问', [doc], [doc['deadline']], subject)
        add(f'去办{topic}前需备齐哪份材料？', '材料查询', [doc], [doc['artifact']], subject)
        add(f'如果要{alias}，向谁递交什么凭证？', '复合问题', [doc],
            [doc['owner'], doc['artifact']], subject)
    for a, b in zip(docs[::2], docs[1::2], strict=True):
        add(f"{a['topic']}和{b['topic']}各要交什么材料？", '跨文档', [a, b],
            [a['artifact'], b['artifact']])
    for question in ['差旅报销的城市分档金额是多少？', '笔记本借用的押金是多少？', '会议室的容纳人数？',
                     '图书采购预算上限是多少？', '办公用品领取地点在哪栋楼？', '停车场节假日如何收费？',
                     '翻译按千字收多少钱？', '园区前台分机号码是多少？']:
        add(question, '无证据', [], [], 'reader')
    for index in [25, 26, 27, 28, 29, 25, 26]:
        doc = docs[index]
        field = '找谁办理' if len(tests) < 148 else '要带哪份材料'
        add(f"{doc['topic']}{field}？", '文档权限', [], [], 'reader')
    return tests


if __name__ == '__main__':
    print(json.dumps(generate_tests(), ensure_ascii=True))
