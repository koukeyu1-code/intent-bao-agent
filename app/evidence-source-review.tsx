"use client";

import { Button, Radio, Space } from "antd";
import { useEffect, useRef, useState } from "react";
import { loadEvidenceSourceReviews, selectEvidenceSource, type EvidenceSourceReviews } from "./api-client";
import type { DictionaryCollection } from "./types";

export function EvidenceSourceReview({ runId, packageVersion, dictionaries, onSaved }: {
  runId: string;
  packageVersion?: number;
  dictionaries: DictionaryCollection;
  onSaved: () => void;
}) {
  const [reviews, setReviews] = useState<EvidenceSourceReviews>();
  const [choices, setChoices] = useState<Record<string, string>>({});
  const [refresh, setRefresh] = useState(0);
  const [loadError, setLoadError] = useState("");
  const [saveMessage, setSaveMessage] = useState("");
  const [busyId, setBusyId] = useState("");
  const writing = useRef(false);

  useEffect(() => {
    let active = true;
    loadEvidenceSourceReviews(runId).then((result) => {
      if (active) { setReviews(result); setLoadError(""); }
    }).catch((error) => {
      if (active) setLoadError(error instanceof Error ? error.message : "无法获取候选来源");
    });
    return () => { active = false; };
  }, [runId, packageVersion, refresh]);

  async function save(reviewId: string) {
    if (!reviews || reviews.can_select === false || !choices[reviewId] || writing.current) return;
    writing.current = true;
    setBusyId(reviewId);
    try {
      await selectEvidenceSource(runId, reviewId, choices[reviewId], reviews.version);
      setSaveMessage("来源已保存，意向草稿可在意向确认台继续复核。");
      onSaved();
    } catch (error) {
      setSaveMessage(error instanceof Error ? error.message : "来源保存失败");
    } finally {
      setReviews(undefined);
      setRefresh((value) => value + 1);
      setBusyId("");
      writing.current = false;
    }
  }

  return (
    <section aria-label="引文来源复核">
      <strong>引文来源复核</strong>
      {loadError ? <p role="alert">{loadError} <Button size="small" onClick={() => setRefresh((value) => value + 1)}>重新读取</Button></p>
        : !reviews ? <p role="status">正在读取候选来源…</p> : null}
      {saveMessage ? <p role="status">{saveMessage}</p> : null}
      {reviews?.can_select === false ?
        <p role="note">{reviews.unavailable_reason || "当前材料或分析批次已变更。请在最新批次完成后复核来源。"}</p> : null}
      {reviews?.items.map((item) => {
        const technology = dictionaries.technologies.find((entry) => entry.id === item.technology_id)?.name;
        const functionName = dictionaries.functions.find((entry) => entry.id === item.function_id)?.name;
        const selected = item.candidates.find((candidate) => candidate.id === item.selected_candidate_id);
        return (
          <div key={item.id} className="material-detail-list">
            <strong>{[technology, functionName].filter(Boolean).join(" · ") || "待核对引文"}</strong>
            <blockquote>{item.quote}</blockquote>
            {selected ? <p>已选来源：{selected.locator}</p> : <>
              <p>{item.reason}</p>
              <Radio.Group aria-label={`选择“${item.quote}”的原件位置`} value={choices[item.id]} disabled={Boolean(busyId) || reviews.can_select === false}
                onChange={(event) => setChoices((current) => ({ ...current, [item.id]: event.target.value }))}>
                <Space direction="vertical">
                  {item.candidates.map((candidate) => <Radio key={candidate.id} value={candidate.id}>
                    {candidate.locator}
                    {candidate.context ? <small className="analysis-status-meta"> {candidate.context}</small> : null}
                  </Radio>)}
                </Space>
              </Radio.Group>
              <Button disabled={!choices[item.id] || Boolean(busyId) || reviews.can_select === false} loading={busyId === item.id}
                onClick={() => void save(item.id)}>确认来源并生成草稿</Button>
            </>}
          </div>
        );
      })}
    </section>
  );
}
