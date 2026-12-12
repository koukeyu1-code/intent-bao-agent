"use client";

import { useEffect, useState } from "react";
import { Button, Image } from "antd";
import { ApiClientError, loadEvidencePage, loadEvidencePreview, type EvidencePreviewInfo } from "./api-client";
import { SpeakerClipPlayback } from "./speaker-clips";
import type { Evidence } from "./types";

export function EvidencePage({ id, page }: { id: string; page: number }) {
  const [image, setImage] = useState<string>();
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    let url: string | undefined;
    void loadEvidencePage(id, controller.signal).then((blob) => {
      if (controller.signal.aborted) return;
      url = URL.createObjectURL(blob);
      setImage(url);
    }).catch((reason: unknown) => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "无法读取 PDF 页面");
    });
    return () => {
      controller.abort();
      if (url) URL.revokeObjectURL(url);
    };
  }, [id]);
  if (error) return <p role="alert">{error}</p>;
  if (!image) return <p role="status">正在读取 PDF 第 {page} 页…</p>;
  return <Image width="100%" src={image} alt={`证据原件 PDF 第 ${page} 页`}
    onError={() => setError("无法显示此 PDF 页面，请关闭预览后重试")} />;
}

export function EvidencePreview({ evidence }: { evidence: Evidence }) {
  const { id, meetingId, quote, timecode, pdfPage } = evidence;
  const [info, setInfo] = useState<EvidencePreviewInfo>();
  const [openedId, setOpenedId] = useState<string>();
  const [failure, setFailure] = useState<{ reason: string; retry: boolean }>();
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    void loadEvidencePreview(id, controller.signal).then((result) => {
      if (controller.signal.aborted) return;
      setFailure(undefined);
      setInfo(result);
    }).catch((error: unknown) => {
      if (controller.signal.aborted) return;
      setFailure({
        reason: error instanceof Error ? error.message : "读取原件信息失败",
        retry: !(error instanceof ApiClientError) || !error.status || error.status >= 500,
      });
    });
    return () => controller.abort();
  }, [id, attempt]);
  if (failure) return <p role={failure.retry ? "alert" : "note"}>{failure.reason} {failure.retry &&
    <Button size="small" onClick={() => { setFailure(undefined); setAttempt((value) => value + 1); }}>重新读取</Button>}</p>;
  if (!info) return <p role="status">正在核对证据来源…</p>;
  if (info.kind === "unavailable") return <p role="note">{info.reason}</p>;
  if (info.id !== id || info.package_id !== meetingId || info.excerpt !== quote || info.locator !== timecode
      || (info.page_no ?? undefined) !== pdfPage) {
    return <p role="alert">原件信息与所选证据不一致，请刷新后核对。</p>;
  }
  if (info.kind === "audio" && !pdfPage) {
    return openedId === id
      ? <SpeakerClipPlayback key={id} evidenceId={id} onClose={() => setOpenedId(undefined)} />
      : <Button onClick={() => setOpenedId(id)}>{info.material_type === "录屏" ? "试听录屏原音" : "试听原音"}</Button>;
  }
  if (info.kind === "pdf" && pdfPage) {
    return <>
      <Button onClick={() => setOpenedId(openedId === id ? undefined : id)}>
        {openedId === id ? "关闭预览" : `查看 PDF 第 ${pdfPage} 页`}
      </Button>
      {openedId === id ? <EvidencePage key={id} id={id} page={pdfPage} /> : null}
    </>;
  }
  return <p role="note">此证据未关联可预览的原件。</p>;
}
