from __future__ import annotations

GENERAL_SUMMARY_PHRASES = [
    "具备扎实的计算机基础、良好的代码编写习惯与协作意识，关注代码质量、可维护性和问题闭环。",
    "掌握软件工程基本方法，能够拆解复杂任务并推进功能开发、测试验证与持续优化。",
    "思路清晰严谨，学习能力较强，能够快速理解业务需求并持续打磨交付质量。",
]

BACKEND_SUMMARY_PHRASES = [
    "熟悉 {skills} 等后端相关技术，具备扎实的计算机基础与良好的工程实现能力。",
    "具备较强的问题分析与动手实践能力，能够围绕业务需求完成模块开发、问题排查与持续优化。",
    "理解 HTTP、TCP/IP、并发编程和常见中间件使用场景，关注系统稳定性、高可用性与可扩展性。",
]

FRONTEND_SUMMARY_PHRASES = [
    "熟悉 {skills} 等前端相关技术，理解组件化开发、接口联调和页面性能优化。",
    "具备良好的交互理解、工程实现能力与问题定位能力，关注交互体验和交付质量。",
    "理解 HTML、CSS、JavaScript 及主流框架生态，能够根据业务需求封装可复用组件并持续优化细节。",
]

MOBILE_SUMMARY_PHRASES = [
    "熟悉 {skills} 等移动端相关技术，理解页面生命周期、网络通信和版本兼容处理。",
    "具备移动端功能开发、问题定位和性能优化能力，关注稳定性、体验一致性与上线质量。",
]

DATA_SUMMARY_PHRASES = [
    "熟悉 {skills} 等数据与算法相关技术，具备扎实的数学基础、数据处理与建模分析能力。",
    "动手能力强，对算法有极大热情，具备良好的文献学习能力，能够对算法进行实现和持续优化。",
    "能够结合业务场景拆解问题，完成数据清洗、特征分析、模型验证与效果优化。",
]

PROJECT_ACTION_PATTERNS = [
    (r"慢查询|SQL|索引|数据库|MySQL", "定位数据库瓶颈并优化"),
    (r"缓存穿透|缓存雪崩|Redis|缓存", "设计缓存策略并优化"),
    (r"消息队列|RabbitMQ|RocketMQ|Kafka|解耦", "引入消息机制并解耦"),
    (r"排查|故障|线上问题|问题定位", "定位并排查"),
    (r"重构|维护", "开发、重构并维护"),
    (r"需求分析|技术方案|方案设计", "拆解需求并设计技术方案"),
    (r"设计", "设计并落地"),
    (r"开发|实现|建设", "设计并实现"),
    (r"分析", "拆解并分析"),
]

PROJECT_RESULT_PATTERNS = [
    (r"扩展", "提升系统扩展性"),
    (r"稳定|线上|故障", "提升线上服务稳定性"),
    (r"性能|响应|耗时|QPS|并发", "改善接口性能表现"),
    (r"权限|认证|登录|SSO", "完善用户认证与权限校验能力"),
    (r"解耦|耦合", "降低模块耦合度"),
    (r"复用|封装", "提高代码复用率"),
]

BACKEND_PROJECT_REFERENCES = [
    "通过慢查询定位数据库瓶颈，结合 SQL 优化与索引调整降低接口响应耗时。",
    "使用 Redis 缓存、分布式锁或消息队列拆解高并发场景，提升系统可用性与吞吐能力。",
    "基于 Spring Boot、MyBatis、MySQL 等技术完成核心业务模块开发，并沉淀可维护的接口实现。",
    "围绕线上问题排查、日志分析和性能瓶颈定位，持续提升服务稳定性。",
]

FRONTEND_PROJECT_REFERENCES = [
    "基于 React 或 Vue 完成页面模块开发，封装可复用组件并提升前端业务交付效率。",
    "结合工程化构建、状态管理和浏览器调试工具，优化页面加载、交互响应和兼容性问题。",
    "通过组件拆分、数据流梳理和接口联调，降低页面复杂度并提升维护效率。",
]

GENERAL_PROJECT_REFERENCES = [
    "围绕需求评审、方案设计、功能开发和测试验证推进项目闭环交付。",
    "对核心模块进行重构和维护，提升代码可读性、扩展性与后续迭代效率。",
    "通过工具化、自动化或流程优化减少重复劳动，提升团队协作效率。",
]

ROLE_SKILL_HINTS = {
    "backend": (
        "java",
        "spring",
        "mybatis",
        "mysql",
        "redis",
        "kafka",
        "zookeeper",
        "nginx",
        "rabbitmq",
        "docker",
        "linux",
        "go",
        "python",
        "后端",
        "分布式",
    ),
    "frontend": (
        "react",
        "vue",
        "typescript",
        "javascript",
        "html",
        "css",
        "vite",
        "webpack",
        "node",
        "前端",
    ),
    "mobile": ("android", "ios", "swift", "objective-c", "kotlin", "flutter", "移动", "客户端"),
    "data": ("python", "numpy", "pandas", "spark", "hadoop", "机器学习", "深度学习", "算法", "数据"),
}


def _role_family(target_role: str) -> str:
    lowered = target_role.lower()
    if any(keyword in lowered for keyword in ("前端", "frontend", "web")):
        return "frontend"
    if any(keyword in lowered for keyword in ("移动", "android", "ios", "客户端")):
        return "mobile"
    if any(keyword in lowered for keyword in ("算法", "数据", "机器学习", "ai", "llm")):
        return "data"
    if any(keyword in lowered for keyword in ("后端", "backend", "java", "go", "python", "服务端")):
        return "backend"
    return "general"


def _prioritized_skills(family: str, skills: list[str]) -> list[str]:
    hints = ROLE_SKILL_HINTS.get(family, ())
    matched = [
        skill
        for skill in skills
        if any(hint in skill.lower() for hint in hints)
    ]
    fallback = [skill for skill in skills if skill not in matched]
    return [*matched, *fallback]


def summary_phrases_for_role(target_role: str, skills: list[str]) -> list[str]:
    family = _role_family(target_role)
    skill_text = "、".join(_prioritized_skills(family, skills)[:4]) or "目标岗位相关技术"
    if family == "backend":
        return [phrase.format(skills=skill_text) for phrase in BACKEND_SUMMARY_PHRASES[:2]]
    if family == "frontend":
        return [phrase.format(skills=skill_text) for phrase in FRONTEND_SUMMARY_PHRASES[:2]]
    if family == "mobile":
        return [phrase.format(skills=skill_text) for phrase in MOBILE_SUMMARY_PHRASES[:2]]
    if family == "data":
        return [phrase.format(skills=skill_text) for phrase in DATA_SUMMARY_PHRASES[:2]]
    return GENERAL_SUMMARY_PHRASES[:2]


def expression_references_for_role(target_role: str, skills: list[str]) -> list[str]:
    family = _role_family(target_role)
    if family == "backend":
        references = [*BACKEND_PROJECT_REFERENCES, *GENERAL_PROJECT_REFERENCES]
    elif family == "frontend":
        references = [*FRONTEND_PROJECT_REFERENCES, *GENERAL_PROJECT_REFERENCES]
    else:
        references = [*GENERAL_PROJECT_REFERENCES, *BACKEND_PROJECT_REFERENCES[:1], *FRONTEND_PROJECT_REFERENCES[:1]]

    terms = [target_role, *skills[:8]]
    matched = [
        reference
        for reference in references
        if any(term and term.lower() in reference.lower() for term in terms)
    ]
    return (matched or references)[:4]
