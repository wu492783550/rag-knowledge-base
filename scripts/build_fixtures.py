"""Create original synthetic fixtures; no private documents or external models."""
from pathlib import Path

from docx import Document
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "evals/fixtures"


def main():
    FIXTURES.mkdir(parents=True, exist_ok=True)
    (FIXTURES / "travel.md").write_text(
        "# 差旅制度\n\n## 报销期限\n\n出差报销需在返回后30天内提交。\n\n"
        "## 所需材料\n\n提交发票和审批单，单据应包含日期。\n", encoding="utf-8"
    )
    document = Document()
    document.add_heading("设备说明", level=1)
    document.add_paragraph("ZX-42 设备仅支持 USB-C 供电。")
    table = document.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "型号"
    table.rows[0].cells[1].text = "保修期"
    row = table.add_row().cells
    row[0].text = "ZX-42"
    row[1].text = "24个月"
    document.save(FIXTURES / "device.docx")
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    pdf = canvas.Canvas(str(FIXTURES / "network.pdf"), invariant=True)
    pdf.setFont("STSong-Light", 12)
    pdf.drawString(50, 780, "网络操作手册")
    pdf.drawString(50, 750, "连接 VPN 后，使用员工账号访问内网。")
    pdf.showPage()
    pdf.setFont("STSong-Light", 12)
    pdf.drawString(50, 780, "遇到 E101 错误时，请重新验证设备证书。")
    pdf.save()
    print("Created Markdown, DOCX and two-page Chinese text PDF fixtures.")


if __name__ == "__main__":
    main()
