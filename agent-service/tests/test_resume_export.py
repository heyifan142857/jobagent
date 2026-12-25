from io import BytesIO
from pathlib import Path
from urllib.parse import unquote

from fastapi.testclient import TestClient
from pypdf import PdfReader

from app.backend_api import _upload_structured
from app.main import app
from app.models import ResumeRequest
from app.resume_profile_infer import infer_target_role_from_resume_text
from app.target_role_normalize import normalize_resume_title
from app.workflows.resume import run_resume

client = TestClient(app)


def test_resume_title_and_projects_survive_structured_round_trip(monkeypatch):
    from app import llm

    monkeypatch.setattr(llm.get_settings(), 'llm_api_key', '')
    text = (Path(__file__).resolve().parents[2] / 'example/resume-flawed-3-sloppy.md').read_text(encoding='utf-8')
    structured = _upload_structured(text, None)
    title = '李紧急 - Java 后端工程师'
    assert structured['headline'] == title
    assert infer_target_role_from_resume_text(text, structured) == 'Java 后端工程师'
    assert '攻城狮' not in structured['summary']
    response = run_resume(ResumeRequest(
        candidate={'name': text.splitlines()[0], 'targetRole': 'JAVA后端攻城狮'},
        structuredResume=structured, structuredResumeEdited=True, targetJobId='job-002',
        resumeText=text, planMode='continue', autoReview=True,
    ))
    for variant in (response.base_resume, response.targeted_resume, response.optimized_resume):
        assert variant.title == title
        assert variant.markdown.splitlines()[0] == '# ' + title
        assert '攻城狮' not in variant.markdown
        assert '2020-2024' in variant.markdown
    assert response.optimized_resume.markdown.count('### ') == 3
    assert 'LLM 不可用' not in response.optimized_resume.markdown
    assert 'BI' not in structured['skills']
    assert '听说过但没用过' in response.optimized_resume.markdown


def test_title_normalization_is_idempotent_and_preserves_other_technologies():
    title = normalize_resume_title('# 李紧急——JAVA后端攻城狮 - JAVA后端攻城狮')
    assert normalize_resume_title(title) == title == '李紧急 - Java 后端工程师'
    assert normalize_resume_title('李明 | JavaScript 前端攻城狮') == '李明 - JavaScript 前端工程师'
    assert normalize_resume_title('C# 开发工程师') == 'C# 开发工程师'


def test_pdf_endpoint_embeds_searchable_chinese_and_latin_text():
    title = '# 李紧急——JAVA后端攻城狮 - JAVA后端攻城狮'
    line = '- 使用 Java、Spring Boot & Redis 开发接口，耗时 < 30 ms。'
    response = client.post('/api/resumes/export', json={
        'title': title, 'markdown': title + '\n## 项目经历\n' + (line + '\n') * 70, 'format': 'PDF',
    })
    assert response.status_code == 200
    assert '李紧急-Java-后端工程师.pdf' in unquote(response.headers['content-disposition'])
    reader = PdfReader(BytesIO(response.content))
    assert len(reader.pages) > 1
    assert reader.metadata.title == '李紧急 - Java 后端工程师'
    text = ''.join(page.extract_text() for page in reader.pages)
    assert reader.metadata.title in text
    assert text.count(line) == 70
    for page in reader.pages:
        fonts = [ref.get_object() for ref in page['/Resources']['/Font'].values()]
        embedded = [f for f in fonts if f['/Subtype'] == '/TrueType']
        assert len(embedded) >= 2
        assert all('/ToUnicode' in f and '/FontFile2' in f['/FontDescriptor'] for f in embedded)


def test_missing_glyph_fails_explicitly_instead_of_returning_broken_pdf():
    response = client.post('/api/resumes/export', json={'format': 'PDF', 'markdown': '缺少字形' + chr(0xffff)})
    assert response.status_code == 422
    assert 'U+FFFF' in response.json()['detail']


def test_pdf_options_embed_wenkai_and_reject_unknown_fonts():
    payload = dict(format='PDF', markdown='简历正文', pdfFont='wenkai', pdfSize=12, pdfMargin=12)
    response = client.post('/api/resumes/export', json=payload)
    assert response.status_code == 200
    page = PdfReader(BytesIO(response.content)).pages[0]
    assert '简历正文' in page.extract_text()
    assert b'LXGWWenKai' in response.content
    assert b'12 Tf' in page.get_contents().get_data()
    assert client.post('/api/resumes/export', json={**payload, 'pdfFont': 'unknown'}).status_code == 422
