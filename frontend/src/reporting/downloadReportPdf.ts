import { API_BASE, getSession } from "../services/api";
import type { Report } from "./types";

export async function downloadReportPdf(report: Report): Promise<void> {
  const session = getSession();
  if (!session) throw new Error("请先登录后下载报告");
  const response = await fetch(API_BASE + "/api/v1/nutrition-reports/" + encodeURIComponent(report.report_id) + "/pdf", {
    headers: { Authorization: "Bearer " + session.access_token, Accept: "application/pdf" },
  });
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    throw new Error(typeof error?.detail === "string" ? error.detail : "报告下载失败，请重试");
  }
  if (!response.headers.get("content-type")?.includes("application/pdf")) {
    throw new Error("服务器未返回 PDF 文件，请重试");
  }
  const url = URL.createObjectURL(await response.blob());
  try {
    const link = document.createElement("a");
    const name = (report.subject_name || "营养报告").replace(/[\\/:*?"<>|\u0000-\u001f]/g, "_");
    link.href = url;
    link.download = name + "-营养报告-" + report.generated_at.slice(0, 10) + "-V" + report.version + ".pdf";
    document.body.appendChild(link);
    link.click();
    link.remove();
  } finally {
    window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
  }
}
