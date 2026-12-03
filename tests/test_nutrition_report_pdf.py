import pymupdf

from app.reporting.pdf import render_report_pdf


def test_report_exports_all_member_rows_across_a4_pages():
    members = [
        {"profile": {"display_name": f"成员{i:02d}", "health_status": ["记录" * 32]}} for i in range(24)
    ]
    members[-1]["profile"]["dislikes"] = ["饮食偏好" * 280 + "段落结束"]
    output = render_report_pdf(
        {
            "report_type": "HOUSEHOLD",
            "subject_name": "测试家庭",
            "generated_at": "2026-01-01T22:00:00Z",
            "version": 2,
            "snapshot_data": {"household": {"name": "测试家庭"}, "members": members},
        }
    )
    with pymupdf.open(stream=output, filetype="pdf") as document:
        assert len(document) > 2
        text = "".join(page.get_text() for page in document)
        assert "2026.01.02" in text
        assert "段落结束" in text.replace("\n", "")
        for i in range(len(members)):
            assert f"成员{i:02d}" in text
        for i, page in enumerate(document, start=1):
            assert f"第 {i} / {len(document)} 页" in page.get_text()
            assert all(block[3] < page.rect.height for block in page.get_text("blocks"))
