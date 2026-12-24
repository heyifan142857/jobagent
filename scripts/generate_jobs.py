#!/usr/bin/env python3
"""Generate a deterministic local jobs pool for JobAgent."""

from __future__ import annotations

import json
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
JOBS_PATH = ROOT_DIR / "data" / "jobs.json"
TARGET_COUNT = 200
PRESERVE_COUNT = 30


COMPANIES = [
    ("星河智联", "南京", "校招求职平台"),
    ("云帆科技", "苏州", "招聘业务中台"),
    ("启航智能", "杭州", "智能体应用"),
    ("跃迁教育", "上海", "在线教育产品"),
    ("青木软件", "无锡", "企业协同工具"),
    ("知数科技", "上海", "数据智能平台"),
    ("蓝桥人才", "南京", "人才服务 SaaS"),
    ("海右智能", "北京", "推荐与搜索系统"),
    ("光年互联", "深圳", "用户增长平台"),
    ("职达未来", "上海", "职业发展服务"),
    ("云鲸运维", "杭州", "云原生基础设施"),
    ("语见科技", "北京", "NLP 评测产品"),
    ("芯动未来", "苏州", "智能硬件平台"),
    ("知策数据", "杭州", "经营分析平台"),
    ("像素求职", "广州", "求职内容社区"),
    ("极客跃迁", "南京", "研发效能平台"),
    ("智问科技", "上海", "AI 面试助手"),
    ("算谷科技", "北京", "机器学习平台"),
    ("远望咨询", "上海", "行业研究服务"),
    ("腾跃人力", "成都", "招聘流程外包"),
    ("逐风互动", "成都", "互动娱乐产品"),
    ("安数科技", "深圳", "风控数据服务"),
    ("新职云", "武汉", "招聘 SaaS 交付"),
    ("求职星球", "广州", "职业内容平台"),
    ("掌上未来", "杭州", "移动求职 App"),
    ("智策引擎", "南京", "算法平台工具"),
    ("启程人力", "西安", "校园招聘项目"),
    ("盾云网络", "北京", "安全治理平台"),
    ("云途科技", "上海", "企业解决方案"),
    ("向阳生涯", "南京", "生涯咨询服务"),
    ("北辰云", "北京", "云服务控制台"),
    ("南栖科技", "深圳", "跨境电商系统"),
    ("澜舟数据", "杭州", "数据开发平台"),
    ("锐意机器人", "苏州", "工业机器人"),
    ("融策金融", "上海", "金融科技业务"),
    ("医智联", "广州", "医疗信息化"),
    ("禾木零售", "成都", "新零售门店系统"),
    ("天枢物流", "武汉", "智慧物流调度"),
    ("鲸准企服", "南京", "企业服务平台"),
    ("曜石游戏", "成都", "游戏研发工具"),
    ("晴川出行", "杭州", "本地出行服务"),
    ("云上能源", "西安", "能源监测平台"),
    ("墨云影像", "深圳", "视觉内容工具"),
]


ROLE_TEMPLATES = [
    {
        "title": "前端开发工程师",
        "jobType": "前端",
        "skills": ["React", "TypeScript", "Vite", "Tailwind CSS", "REST API"],
        "educationRequirement": "本科及以上",
        "description": "负责{domain}的 Web 端功能开发，参与组件封装、性能优化与业务迭代。",
        "tags": ["前端", "Web", "React"],
    },
    {
        "title": "前端开发实习生",
        "jobType": "前端",
        "skills": ["JavaScript", "React", "CSS", "接口联调", "组件开发"],
        "educationRequirement": "本科在读",
        "description": "参与{domain}页面开发与交互优化，配合完成需求拆解和接口联调。",
        "tags": ["前端", "实习", "组件"],
    },
    {
        "title": "Java后端开发工程师",
        "jobType": "后端",
        "skills": ["Java", "Spring Boot", "MySQL", "Redis", "接口设计"],
        "educationRequirement": "本科及以上",
        "description": "建设{domain}后端服务，负责核心接口、数据模型和业务稳定性优化。",
        "tags": ["后端", "Java", "Spring"],
    },
    {
        "title": "Go后端开发工程师",
        "jobType": "后端",
        "skills": ["Go", "MySQL", "Redis", "微服务", "消息队列"],
        "educationRequirement": "本科及以上",
        "description": "参与{domain}高并发服务研发，完善服务治理、缓存和异步任务链路。",
        "tags": ["后端", "Go", "微服务"],
    },
    {
        "title": "Python后端开发工程师",
        "jobType": "后端",
        "skills": ["Python", "FastAPI", "PostgreSQL", "Redis", "异步任务"],
        "educationRequirement": "本科及以上",
        "description": "负责{domain}的数据接口和后台能力建设，提升服务可维护性和交付效率。",
        "tags": ["后端", "Python", "FastAPI"],
    },
    {
        "title": "全栈开发工程师",
        "jobType": "全栈",
        "skills": ["React", "TypeScript", "Java", "Spring Boot", "SQL"],
        "educationRequirement": "本科及以上",
        "description": "端到端负责{domain}功能建设，覆盖前端体验、后端接口和上线支持。",
        "tags": ["全栈", "平台", "交付"],
    },
    {
        "title": "AI应用开发工程师",
        "jobType": "AI",
        "skills": ["Python", "FastAPI", "LangChain", "Prompt Engineering", "LLM"],
        "educationRequirement": "本科及以上",
        "description": "围绕{domain}构建智能助手能力，设计工具调用、提示词和评测流程。",
        "tags": ["AI", "Agent", "大模型"],
    },
    {
        "title": "NLP算法工程师",
        "jobType": "AI",
        "skills": ["Python", "NLP", "Transformers", "模型评测", "数据处理"],
        "educationRequirement": "硕士优先",
        "description": "负责{domain}文本理解与生成能力优化，参与语料构建、模型评估和效果迭代。",
        "tags": ["NLP", "算法", "大模型"],
    },
    {
        "title": "推荐算法工程师",
        "jobType": "算法",
        "skills": ["Python", "推荐系统", "机器学习", "特征工程", "召回排序"],
        "educationRequirement": "硕士优先",
        "description": "优化{domain}推荐链路，提升召回、排序和个性化推荐效果。",
        "tags": ["算法", "推荐", "机器学习"],
    },
    {
        "title": "计算机视觉算法工程师",
        "jobType": "算法",
        "skills": ["Python", "OpenCV", "PyTorch", "图像识别", "模型部署"],
        "educationRequirement": "硕士优先",
        "description": "研发{domain}视觉识别能力，负责数据清洗、模型训练和部署验证。",
        "tags": ["算法", "CV", "PyTorch"],
    },
    {
        "title": "机器学习平台工程师",
        "jobType": "AI",
        "skills": ["Python", "Docker", "Kubernetes", "MLOps", "模型部署"],
        "educationRequirement": "本科及以上",
        "description": "建设{domain}模型训练、部署和监控平台，提升算法上线效率。",
        "tags": ["AI", "MLOps", "平台"],
    },
    {
        "title": "数据分析师",
        "jobType": "数据",
        "skills": ["SQL", "Python", "数据可视化", "A/B测试", "统计分析"],
        "educationRequirement": "本科及以上",
        "description": "分析{domain}业务数据，输出指标看板、实验结论和增长建议。",
        "tags": ["数据", "分析", "策略"],
    },
    {
        "title": "数据开发工程师",
        "jobType": "数据",
        "skills": ["SQL", "Python", "Spark", "数据仓库", "ETL"],
        "educationRequirement": "本科及以上",
        "description": "负责{domain}数据链路建设，维护离线数仓、数据质量和指标口径。",
        "tags": ["数据", "开发", "数仓"],
    },
    {
        "title": "BI工程师",
        "jobType": "数据",
        "skills": ["SQL", "BI", "数据建模", "报表分析", "指标体系"],
        "educationRequirement": "本科及以上",
        "description": "搭建{domain}经营分析体系，沉淀数据模型、报表和自助分析能力。",
        "tags": ["BI", "数据", "看板"],
    },
    {
        "title": "产品经理",
        "jobType": "产品",
        "skills": ["需求分析", "原型设计", "数据分析", "项目推进", "跨团队协作"],
        "educationRequirement": "本科及以上",
        "description": "负责{domain}需求调研、方案设计和迭代推进，持续优化用户体验。",
        "tags": ["产品", "需求", "增长"],
    },
    {
        "title": "AI产品经理",
        "jobType": "产品",
        "skills": ["Prompt设计", "用户研究", "竞品分析", "PRD", "数据复盘"],
        "educationRequirement": "本科及以上",
        "description": "规划{domain}智能化功能，推动需求验证、效果评估和产品落地。",
        "tags": ["产品", "AI", "大模型"],
    },
    {
        "title": "数据产品经理",
        "jobType": "产品",
        "skills": ["SQL", "需求分析", "BI", "原型设计", "指标体系"],
        "educationRequirement": "本科及以上",
        "description": "负责{domain}数据产品规划，建设指标、权限、报表和分析体验。",
        "tags": ["产品", "数据", "平台"],
    },
    {
        "title": "UI设计师",
        "jobType": "设计",
        "skills": ["Figma", "视觉设计", "交互设计", "设计系统", "用户研究"],
        "educationRequirement": "本科及以上",
        "description": "负责{domain}核心界面和交互设计，沉淀组件规范和视觉资产。",
        "tags": ["设计", "UI", "交互"],
    },
    {
        "title": "用户体验研究员",
        "jobType": "设计",
        "skills": ["用户访谈", "问卷分析", "可用性测试", "数据分析", "报告撰写"],
        "educationRequirement": "本科及以上",
        "description": "围绕{domain}用户体验开展研究，输出洞察并推动产品体验优化。",
        "tags": ["设计", "用户研究", "体验"],
    },
    {
        "title": "测试开发工程师",
        "jobType": "测试",
        "skills": ["Python", "自动化测试", "Pytest", "接口测试", "CI/CD"],
        "educationRequirement": "本科及以上",
        "description": "建立{domain}自动化测试体系，保障核心链路质量和发布稳定性。",
        "tags": ["测试", "自动化", "质量"],
    },
    {
        "title": "质量保障工程师",
        "jobType": "测试",
        "skills": ["功能测试", "接口测试", "缺陷管理", "测试用例", "JMeter"],
        "educationRequirement": "本科及以上",
        "description": "负责{domain}测试计划、用例设计和缺陷跟进，提升交付质量。",
        "tags": ["测试", "QA", "交付"],
    },
    {
        "title": "DevOps工程师",
        "jobType": "运维",
        "skills": ["Linux", "Docker", "Kubernetes", "CI/CD", "Prometheus"],
        "educationRequirement": "本科及以上",
        "description": "建设{domain}发布流水线、监控告警和容器化运维能力。",
        "tags": ["运维", "DevOps", "云原生"],
    },
    {
        "title": "SRE工程师",
        "jobType": "运维",
        "skills": ["Linux", "可观测性", "故障演练", "Kubernetes", "容量规划"],
        "educationRequirement": "本科及以上",
        "description": "保障{domain}服务稳定性，负责监控、容量、应急和持续改进。",
        "tags": ["运维", "SRE", "稳定性"],
    },
    {
        "title": "信息安全工程师",
        "jobType": "安全",
        "skills": ["网络安全", "渗透测试", "Linux", "漏洞分析", "Python"],
        "educationRequirement": "本科及以上",
        "description": "负责{domain}安全治理、漏洞排查和攻防演练支撑。",
        "tags": ["安全", "渗透", "治理"],
    },
    {
        "title": "风控策略工程师",
        "jobType": "风控",
        "skills": ["SQL", "Python", "规则引擎", "风险控制", "报表分析"],
        "educationRequirement": "本科及以上",
        "description": "建设{domain}风控策略，完善规则监控、效果评估和风险识别能力。",
        "tags": ["风控", "策略", "数据"],
    },
    {
        "title": "Android开发工程师",
        "jobType": "移动端",
        "skills": ["Kotlin", "Android", "Jetpack", "性能优化", "REST API"],
        "educationRequirement": "本科及以上",
        "description": "负责{domain} Android 端功能开发，优化稳定性、性能和用户体验。",
        "tags": ["移动端", "Android", "Kotlin"],
    },
    {
        "title": "iOS开发工程师",
        "jobType": "移动端",
        "skills": ["Swift", "iOS", "UIKit", "性能优化", "REST API"],
        "educationRequirement": "本科及以上",
        "description": "负责{domain} iOS 端研发，参与架构优化、接口联调和体验打磨。",
        "tags": ["移动端", "iOS", "Swift"],
    },
    {
        "title": "Flutter开发工程师",
        "jobType": "移动端",
        "skills": ["Flutter", "Dart", "状态管理", "移动端调试", "REST API"],
        "educationRequirement": "本科及以上",
        "description": "参与{domain}跨端应用建设，提升页面复用、调试效率和交互一致性。",
        "tags": ["移动端", "Flutter", "跨端"],
    },
    {
        "title": "游戏客户端开发工程师",
        "jobType": "客户端",
        "skills": ["C++", "Unity", "性能优化", "图形渲染", "调试"],
        "educationRequirement": "本科及以上",
        "description": "参与{domain}客户端功能开发，优化渲染性能、交互反馈和稳定性。",
        "tags": ["客户端", "游戏", "C++"],
    },
    {
        "title": "嵌入式软件工程师",
        "jobType": "嵌入式",
        "skills": ["C", "C++", "RTOS", "串口通信", "系统调试"],
        "educationRequirement": "本科及以上",
        "description": "负责{domain}设备端软件开发，完成驱动适配、通信协议和联调测试。",
        "tags": ["嵌入式", "硬件", "底层"],
    },
    {
        "title": "解决方案工程师",
        "jobType": "解决方案",
        "skills": ["演示讲解", "技术方案", "需求分析", "PPT", "跨团队协同"],
        "educationRequirement": "本科及以上",
        "description": "面向{domain}客户提供售前方案、产品演示和技术落地支持。",
        "tags": ["售前", "方案", "沟通"],
    },
    {
        "title": "B端实施顾问",
        "jobType": "实施",
        "skills": ["需求沟通", "培训交付", "SQL", "文档编写", "项目管理"],
        "educationRequirement": "本科及以上",
        "description": "负责{domain}项目交付，完成客户调研、配置实施和培训支持。",
        "tags": ["实施", "客户成功", "SaaS"],
    },
    {
        "title": "客户成功经理",
        "jobType": "客户成功",
        "skills": ["客户沟通", "需求跟进", "数据复盘", "项目协调", "续约运营"],
        "educationRequirement": "本科及以上",
        "description": "维护{domain}重点客户，推动使用增长、问题闭环和续约转化。",
        "tags": ["客户成功", "服务", "运营"],
    },
    {
        "title": "产品运营专员",
        "jobType": "运营",
        "skills": ["数据分析", "活动运营", "文案策划", "Excel", "沟通协作"],
        "educationRequirement": "本科及以上",
        "description": "负责{domain}用户运营、活动策划和数据复盘，提升活跃与转化。",
        "tags": ["运营", "活动", "增长"],
    },
    {
        "title": "新媒体运营专员",
        "jobType": "内容",
        "skills": ["内容策划", "新媒体", "采访写作", "短视频运营", "用户洞察"],
        "educationRequirement": "本科及以上",
        "description": "负责{domain}内容栏目和新媒体矩阵运营，输出专题、案例和传播素材。",
        "tags": ["内容", "新媒体", "增长"],
    },
    {
        "title": "商业分析师",
        "jobType": "商业",
        "skills": ["Excel", "PPT", "行业研究", "数据分析", "沟通表达"],
        "educationRequirement": "本科及以上",
        "description": "支持{domain}商业分析，输出市场洞察、经营复盘和策略建议。",
        "tags": ["商业", "分析", "咨询"],
    },
    {
        "title": "项目经理",
        "jobType": "项目",
        "skills": ["项目管理", "进度跟踪", "风险识别", "跨团队沟通", "文档沉淀"],
        "educationRequirement": "本科及以上",
        "description": "负责{domain}项目计划、过程推进和风险管理，保障跨团队交付。",
        "tags": ["项目", "管理", "交付"],
    },
    {
        "title": "人力资源专员",
        "jobType": "人力",
        "skills": ["招聘执行", "面试安排", "人才盘点", "沟通协调", "Excel"],
        "educationRequirement": "本科及以上",
        "description": "支持{domain}团队招聘、候选人沟通和人才数据整理。",
        "tags": ["人力", "招聘", "校招"],
    },
    {
        "title": "销售运营专员",
        "jobType": "运营",
        "skills": ["数据整理", "CRM", "流程优化", "沟通协调", "文档能力"],
        "educationRequirement": "本科及以上",
        "description": "支持{domain}销售团队开展流程运营、线索管理和业绩分析。",
        "tags": ["运营", "销售", "流程"],
    },
]


ROLE_WEIGHTS = {
    "前端开发工程师": 7,
    "Java后端开发工程师": 7,
    "AI应用开发工程师": 7,
    "数据分析师": 6,
    "产品经理": 6,
    "测试开发工程师": 5,
    "Go后端开发工程师": 4,
    "Python后端开发工程师": 4,
    "全栈开发工程师": 4,
    "数据开发工程师": 4,
    "前端开发实习生": 3,
    "UI设计师": 3,
    "DevOps工程师": 3,
    "产品运营专员": 3,
}


def load_preserved_jobs() -> list[dict]:
    if not JOBS_PATH.exists():
        return []
    jobs = json.loads(JOBS_PATH.read_text(encoding="utf-8"))
    return jobs[:PRESERVE_COUNT]


def role_sequence() -> list[int]:
    sequence: list[int] = []
    max_weight = max(ROLE_WEIGHTS.values(), default=1)
    for round_index in range(max_weight):
        for index, role in enumerate(ROLE_TEMPLATES):
            if ROLE_WEIGHTS.get(role["title"], 1) > round_index:
                sequence.append(index)
    return sequence


def generated_jobs(start_index: int, needed: int, preserved_jobs: list[dict]) -> list[dict]:
    jobs: list[dict] = []
    sequence = role_sequence()
    company_count = len(COMPANIES)
    used_company_titles = {(job["company"], job["title"]) for job in preserved_jobs}

    for offset in range(needed):
        number = start_index + offset
        company_index = offset // 4
        company, city, domain = COMPANIES[company_index % company_count]
        cursor = company_index * 11 + offset
        role = ROLE_TEMPLATES[sequence[cursor % len(sequence)]]
        for attempt in range(len(sequence)):
            candidate = ROLE_TEMPLATES[sequence[(cursor + attempt) % len(sequence)]]
            if (company, candidate["title"]) not in used_company_titles:
                role = candidate
                break
        used_company_titles.add((company, role["title"]))

        tags = list(dict.fromkeys([*role["tags"], city, domain.split()[0]]))[:5]
        jobs.append(
            {
                "id": f"job-{number:03d}",
                "title": role["title"],
                "company": company,
                "city": city,
                "jobType": role["jobType"],
                "skills": role["skills"],
                "educationRequirement": role["educationRequirement"],
                "description": role["description"].format(domain=domain),
                "tags": tags,
            }
        )
    return jobs


def validate(jobs: list[dict]) -> None:
    ids = [job["id"] for job in jobs]
    if len(jobs) != TARGET_COUNT:
        raise ValueError(f"Expected {TARGET_COUNT} jobs, got {len(jobs)}")
    if len(ids) != len(set(ids)):
        raise ValueError("Job IDs must be unique")

    required_keys = {"id", "title", "company", "city", "jobType", "skills", "educationRequirement", "description", "tags"}
    for job in jobs:
        missing = required_keys.difference(job)
        if missing:
            raise ValueError(f"{job.get('id', '<unknown>')} missing keys: {sorted(missing)}")
        if not isinstance(job["skills"], list) or len(job["skills"]) < 5:
            raise ValueError(f"{job['id']} must have at least 5 skills")
        if not isinstance(job["tags"], list) or len(job["tags"]) < 3:
            raise ValueError(f"{job['id']} must have at least 3 tags")


def main() -> None:
    preserved = load_preserved_jobs()
    if len(preserved) > PRESERVE_COUNT:
        preserved = preserved[:PRESERVE_COUNT]

    needed = TARGET_COUNT - len(preserved)
    jobs = [*preserved, *generated_jobs(len(preserved) + 1, needed, preserved)]
    validate(jobs)
    JOBS_PATH.write_text(json.dumps(jobs, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(jobs)} jobs to {JOBS_PATH}")


if __name__ == "__main__":
    main()
