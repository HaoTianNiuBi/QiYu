"""Local, synthetic retrieval ablation. Run with python evaluate_competition.py.

This deliberately measures source selection and elapsed *machine* time, not answer
accuracy on student records or a human productivity effect. No key or service.
"""
from argparse import ArgumentParser
from collections import Counter
from contextlib import nullcontext
import json
import math
import sqlite3
import statistics
from time import perf_counter
from unittest.mock import patch

import knowledge
import semantic_retrieval as semantic
import semantic_rerank as rerank

# Each query has exactly one designated source. These are exploratory, authored examples.
SAMPLES = [
    ('离开宿舍超过两晚，需向生活老师登记去向。', '回家住三个晚上得和谁说一声？'),
    ('体育馆的羽毛球场只开放至晚九点。', '晚上打球最迟能打到几点？'),
    ('纸质在读证明可在一教大厅自助打印。', '想办一张我还在这里上学的证明，去哪儿取？'),
    ('教学区禁止电动车进入，请停放在东门停车棚。', '骑电瓶车上课，车该放哪儿？'),
    ('跨院系选课应先取得开课学院教学秘书同意。', '想去别的学院修门课，要谁点头？'),
    ('学生食堂支持刷脸和校园卡两种支付方式。', '没带饭卡能靠人脸付午餐钱吗？'),
    ('实验室实行双人值守制度，严禁独自操作设备。', '可以一个人进实验室用仪器吗？'),
    ('图书超期会暂停外借资格，归还后次日恢复。', '书还晚了，什么时候能再借？'),
    ('补考安排将在开学后第二周由教务处公布。', '上次没考过，再考的时间谁来通知？'),
    ('因故无法参加体测，凭医院证明申请缓测。', '身体不舒服想把体育测试改天，要带啥材料？'),
    ('辅导员每周三下午在综合楼二楼接待来访。', '周三去哪找辅导员面谈？'),
    ('食堂二楼提供清真窗口和素食套餐。', '不吃肉的同学在哪层吃饭？'),
    ('宿舍热水供应时段为每天十八点至二十三点。', '晚上洗澡能用热水到几点？'),
    ('离校前须交还寝室钥匙并结清水电费用。', '毕业退宿时除了还钥匙还得交清什么钱？'),
]
NEGATIVE = ['火星上为什么有沙尘暴？', '古典吉他怎么调弦？', '长江的源头在哪？', '猫咪一天睡几个小时？',
            '怎么冲一杯卡布奇诺？', '怎样计算圆的面积？']


# Second wave. Its punctuation-sensitive miss became a regression test.
SECOND = [
    ('实验器材的借用由学院资产管理员统一办理。', '想把实验室设备带去做展示，手续找谁办？'),
    ('校医院周日仅设急诊，常规门诊暂停。', '星期天去校医那里能正常看病吗？'),
    ('图书馆研修室实行提前二十四小时预约制。', '小组讨论的房间要早多久预订？'),
    ('创新项目经费不得用于购买个人电子产品。', '我能用项目的钱给自己买台手机吗？'),
    ('寒假申请留校者应于离校前完成宿舍安全教育。', '放寒假不回家，要先参加什么培训？'),
    ('每名研究助理每月工作时长不能超过四十小时。', '给导师做科研助理一个月最多干多久？'),
    ('本届辩论赛每支参赛队必须有一名替补。', '参加辩论要不要准备候补队员？'),
    ('学生事务中心设有轮椅免费租用点。', '行动不方便能到哪里借一辆轮椅？'),
    ('门禁卡损坏请携带旧卡到信息中心更换。', '宿舍刷不开门，补办卡要带什么？'),
    ('违规占座的物品将统一移交图书馆总服务台。', '留在自习位上的书被收走了，去哪取？'),
    ('长跑打卡每次有效距离不低于两公里。', '一次跑多少才算校园跑成绩？'),
    ('校车在法定节假日期间停止运行。', '国庆节还有学校的班车坐吗？'),
]
SECOND_NEGATIVE = ['天上的云为什么会飘？', '法语里的早上好怎么说？', '电脑鼠标突然卡住了怎么办？',
                   '下一次日食在哪天？', '怎样给家里的盆栽换土？', '煮玉米需要几分钟？']


# Additional uncalibrated scenarios after the punctuation change. Keep the
# negative set deliberately close to the subject matter of the notices.
EXTENDED = [
    ('本科生可在每学期第二周内办理退选。', '选了门不想上的课，什么时候还能取消？'),
    ('二号教学楼的直饮水机自今日起暂停供水，维修期三天。', '二教打不了水要等多久？'),
    ('遗失校园卡应先在自助终端办理挂失，再申请补卡。', '饭卡掉了，重新办之前要先干嘛？'),
    ('英语角活动逢周三晚在湖畔广场举行。', '想和同学练英文口语，去哪里集合？'),
    ('实践学时由指导教师录入，学生无需自行申报。', '参加志愿活动得到的课时我自己填吗？'),
    ('体育器材借出后须在当天闭馆前归还。', '借的球拍能留到明天再还吗？'),
    ('宿舍楼仅在周末允许家长登记探访。', '爸妈平时可以来寝室看我吗？'),
    ('学校为家庭经济困难的学生提供教材费用减免。', '家里负担重，买课本有没有补助？'),
    ('涉及多名作者的参赛作品须标注各成员分工。', '我们合写了一个项目，要写清每个人干了什么吗？'),
    ('课程成绩复核只能在公示后五个工作日内提出。', '觉得期末分数不对，最迟什么时候能申请重查？'),
    ('跨校区通勤车辆需提前一天在线预约。', '明早去另一个校区坐班车，今天得在网上订吗？'),
    ('毕业设计指导记录需由导师签名后归档。', '毕设的过程材料最后要谁签字？'),
]
EXTENDED_NEGATIVE = ['校门口哪家餐馆便宜？', '健身房办年卡多少钱？', '国庆节图书馆开门吗？',
                     '比赛用的电脑能不能充电？', '校园里丢了钥匙去哪里找？', '今天操场是否适合跑步？']


# Different wording written after the retrieval changes. The same 38 sources
# stay in one library; these are synthetic probes, not an independent user study.
PARAPHRASES = [
    '今晚开始连续三天不回寝室，有没有报备要求？',
    '想订个晚上九点半的羽球场还行吗？',
    '办理学生签证要交在校证明，在哪儿能打出来？',
    '上课骑的电动车能直接停在教学楼下吗？',
    '选外院的课程需要先征得谁的许可？',
    '在校内吃午饭可以用哪两种方式结账？',
    '搞实验时只有我一个人在场可以开机器吗？',
    '上周借的书逾期了，今天还完什么时候能再借？',
    '这学期没通过的课程，重考日程何时出来？',
    '生病赶不上体质测试，要交什么才能延期？',
    '周三去哪里能当面找辅导员聊一聊？',
    '吃素的学生要去饭堂的几楼？',
    '寝室每天几点以后才有热水？',
    '退寝时要归还什么，哪些欠费要补齐？',
    '临时借一台实验设备应该联系哪个老师？',
    '周天校医务室还有普通门诊吗？',
    '和组员约一间图书馆讨论室能不能当天申请？',
    '能拿项目预算给自己换手机吗？',
    '寒假住寝室是不是要上安全课？',
    '科研助理每个月的工时有上限吗？',
    '辩论队只报名正式队员行不行？',
    '在学校借轮椅要收费吗？',
    '进楼用的卡坏了去什么地方换新？',
    '图书馆清理占位物品后把东西放在哪？',
    '跑步打卡只跑了一公里有效吗？',
    '五一放假的时候校车照常发车吗？',
    '开学第三周才想退课还来得及吗？',
    '二号楼饮水设备要修几天？',
    '校园一卡通找不到了，能直接办一张新的吗？',
    '每周哪天能在湖边参加英语交流活动？',
    '社会实践的时数是老师登记还是自己提交？',
    '下午借走的体育用品可以隔天再送回来吗？',
    '工作日妈妈能登记录入宿舍楼来看我吗？',
    '家庭经济有困难的同学能少交些书本费吗？',
    '联合参赛要不要注明各自负责的部分？',
    '课程分数公布后有几天时间可以提异议？',
    '去别的校区乘班车要提前多久约座？',
    '学生毕业课题的指导过程存档前需要签字吗？',
]
PARAPHRASE_NEGATIVE = [
    '学校食堂几点开始卖夜宵？', '学生宿舍允许养猫吗？', '校车单程票价是多少？',
    '新生入学要带几张证件照？', '周末自习教室能开空调吗？', '学校什么时候开始放暑假？',
    '班干部竞选需要准备多长的演讲？', '报名参加英语六级需要什么资格？',
    '剪辑短视频怎么消除环境杂音？', '数学建模竞赛在哪个网站提交论文？',
    '想申请去国外交换需要多少绩点？', '宿舍宽带连不上怎么报修？',
]


def corpus(samples):
    c = sqlite3.connect(':memory:')
    c.row_factory = sqlite3.Row
    c.executescript(knowledge.SCHEMA)
    for i, (body, _) in enumerate(samples):
        name = f'材料{i:02d}.txt'
        raw = body.encode()
        knowledge.save_file(c, 'fixture', 'fixture', str(i), name, name[:-4], 'other', raw,
                            knowledge.parse_file(name, raw), 1)
    return c


def run(samples=SAMPLES, negatives=NEGATIVE, repeats=3):
    # Synthetic, fully authorized texts in a throwaway database. API permission tests
    # live in the regular suite. No user DB or external model is ever consulted here.
    c = corpus(samples)
    started = perf_counter()
    present = bool(semantic.encoder())
    result = {'source': 'synthetic', 'onnx': present, 'startup_ms': round(1000*(perf_counter()-started), 2),
              'questions': len(samples), 'unrelated': len(negatives), 'repeats': repeats}
    result['rerank'] = False
    if present and rerank.enabled():
        started = perf_counter()
        result['rerank'] = rerank.order('测试模型加载', ['用于加载的虚构样本。']) is not None
        result['rerank_startup_ms'] = round(1000*(perf_counter()-started), 2)
    queries = [(str(i), q) for i, (_,q) in enumerate(samples)] + [(None,q) for q in negatives]
    try:
        for name, context in [
                ('literal', patch.object(semantic, 'should_expand', return_value=False)),
                ('concepts', patch.object(semantic, 'encoder', return_value=None)),
                ('hybrid', patch.object(rerank, 'enabled', return_value=False)),
                ('reranked', nullcontext())]:
            if name == 'reranked' and not result['rerank']:
                continue
            records, times, counts = [], [], Counter()
            with context:
                for repeat in range(repeats):
                    for expected, question in queries:
                        started = perf_counter()
                        docs = knowledge.evidence(c, 'fixture', 'fixture', question, lambda _: True)
                        times.append(1000*(perf_counter()-started))
                        if repeat:
                            continue
                        returned = [d['id'] for d in docs]
                        if expected is None:
                            ok = not returned
                            counts['empty'] += int(ok)
                        else:
                            ok = returned[:1] == [expected]
                            counts['top1'] += int(ok)
                            counts['top3'] += int(expected in returned[:3])
                        records.append({'q': question, 'gold': expected, 'ids': returned, 'ok': ok})
            result[name] = {**counts, 'median_ms': round(statistics.median(times), 2),
                            'p95_ms': round(sorted(times)[math.ceil(len(times)*.95)-1], 2), 'records': records}
    finally:
        c.close()
    return result


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--verbose', action='store_true')
    sets = parser.add_mutually_exclusive_group()
    sets.add_argument('--second', action='store_true', help='Use the second set of questions.')
    sets.add_argument('--extended', action='store_true', help='Run extra scenarios with near-topic negatives.')
    sets.add_argument('--combined', action='store_true', help='Mix all three sets in one larger library.')
    sets.add_argument('--paraphrases', action='store_true', help='Alternate wording on the same mixed corpus.')
    parser.add_argument('--repeats', type=int, default=3, choices=range(1, 11))
    args = parser.parse_args()
    samples, negative = ((EXTENDED, EXTENDED_NEGATIVE) if args.extended else
                         (SECOND, SECOND_NEGATIVE) if args.second else (SAMPLES, NEGATIVE))
    if args.combined or args.paraphrases:
        samples = SAMPLES + SECOND + EXTENDED
        negative = NEGATIVE + SECOND_NEGATIVE + EXTENDED_NEGATIVE
    if args.paraphrases:
        samples = [(s[0], q) for s, q in zip(samples, PARAPHRASES, strict=True)]
        negative = PARAPHRASE_NEGATIVE
    report = run(samples, negative, args.repeats)
    if not args.verbose:
        for key in ('literal', 'concepts', 'hybrid', 'reranked'):
            if key in report:
                report[key].pop('records')
    print(json.dumps(report, ensure_ascii=False, indent=2))
