"use client";

import { useEffect, useRef, useState } from "react";
import { Button, Checkbox } from "antd";
import { loadEvidenceAudio, loadSpeakerDetail, loadSpeakerSegmentAudio, type SpeakerSegmentDetail } from "./api-client";

interface SpeakerDetails {
  speakerId: string;
  version: number;
  segments?: SpeakerSegmentDetail[];
  error?: string;
}

export function useSpeakerSegments(speakerId?: string, version = 0) {
  const [details, setDetails] = useState<SpeakerDetails>();
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!speakerId) return;
    const controller = new AbortController();
    void loadSpeakerDetail(speakerId, controller.signal).then(({ segments }) => {
      if (!controller.signal.aborted) setDetails({ speakerId, version, segments });
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setDetails({ speakerId, version,
        error: error instanceof Error ? error.message : "请稍后重试" });
    });
    return () => controller.abort();
  }, [speakerId, version, attempt]);
  return {
    details: details && details.speakerId === speakerId && details.version === version ? details : undefined,
    retry: () => { setDetails(undefined); setAttempt((value) => value + 1); },
  };
}

function clipTime(ms: number) {
  const seconds = Math.floor(ms / 1000);
  const parts = [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60];
  const time = parts.map((value) => String(value).padStart(2, "0")).join(":");
  return ms % 1000 ? `${time}.${String(ms % 1000).padStart(3, "0")}` : time;
}

type ClipSource =
  | { speakerId: string; segmentId: string; evidenceId?: never }
  | { evidenceId: string; speakerId?: never; segmentId?: never };

export function SpeakerClipPlayback({ speakerId, segmentId, evidenceId, onClose }: ClipSource & { onClose: () => void }) {
  const player = useRef<HTMLAudioElement>(null);
  const [phase, setPhase] = useState<"loading" | "ready" | "ended" | "error">("loading");
  const [hint, setHint] = useState("");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const audio = player.current;
    if (!audio) return;
    const controller = new AbortController();
    let url: string | undefined;
    const request = evidenceId !== undefined
      ? loadEvidenceAudio(evidenceId, controller.signal)
      : loadSpeakerSegmentAudio(speakerId, segmentId, controller.signal);
    void request.then(async (blob) => {
      if (controller.signal.aborted) return;
      url = URL.createObjectURL(blob);
      audio.src = url;
      setPhase("ready");
      try {
        await audio.play();
      } catch (error) {
        if (error instanceof Error && error.name === "NotAllowedError") {
          if (!controller.signal.aborted) setHint("请点击播放器的播放键试听");
        } else {
          throw error;
        }
      }
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) {
        setPhase("error");
        setHint(error instanceof Error ? error.message : "无法播放这段原音");
      }
    });
    return () => {
      controller.abort();
      if (url) {
        audio.pause();
        audio.removeAttribute("src");
        audio.load();
        URL.revokeObjectURL(url);
      }
    };
  }, [speakerId, segmentId, evidenceId, attempt]);

  return <div className="speaker-clip-player">
    <audio ref={player} aria-label="片段原音" controls preload="none" hidden={phase === "loading" || phase === "error"}
      onPlay={() => { setPhase("ready"); setHint(""); }}
      onEnded={() => setPhase("ended")}
      onError={() => { setPhase("error"); setHint("浏览器无法解码此片段"); }} />
    {phase === "loading" ? <span role="status">正在读取原音…</span> : null}
    {hint ? <span role={phase === "error" ? "alert" : "status"}>{hint}</span> : null}
    {phase === "ended" ? <Button size="small" onClick={() => {
      const audio = player.current;
      if (audio) {
        audio.currentTime = 0;
        void audio.play().catch(() => setHint("请点击播放器的播放键试听"));
      }
    }}>重播</Button> : null}
    {phase === "error" ? <Button size="small" onClick={() => {
      setPhase("loading"); setHint(""); setAttempt((value) => value + 1);
    }}>重试试听</Button> : null}
    <Button size="small" onClick={onClose}>{phase === "loading" ? "取消读取" : "关闭试听"}</Button>
  </div>;
}

export function SpeakerClips({ speakerId, details, canPlay, retry, selected, onSelect }: {
  speakerId: string;
  details?: SpeakerDetails;
  canPlay: boolean;
  retry: () => void;
  selected?: Set<string>;
  onSelect?: (id: string, checked: boolean) => void;
}) {
  const [playingId, setPlayingId] = useState<string>();
  if (!details) return <p role="status">正在读取转写片段…</p>;
  if (details.error) return <p role="alert">读取片段失败：{details.error} <Button size="small" onClick={retry}>重新读取</Button></p>;
  if (!details.segments?.length) return <p>该说话人没有转写片段</p>;
  return <section aria-label="说话人转写片段">
    {!canPlay ? <p>当前账号仅可查看转写</p> : null}
    <div className="split-segment-list">
      {details.segments.map((segment) => {
        const range = `${clipTime(segment.start_ms)}–${clipTime(segment.end_ms)}`;
        return <div key={segment.id} className="split-segment-item">
          <div className="speaker-clip-actions">
            {selected && onSelect ? <Checkbox checked={selected.has(segment.id)}
              onChange={(event) => onSelect(segment.id, event.target.checked)}>{range}</Checkbox> : <span>{range}</span>}
            {canPlay && (segment.playback_available
              ? playingId !== segment.id && <Button size="small" aria-label={`试听 ${range}`}
                  onClick={() => setPlayingId(segment.id)}>试听</Button>
              : <span>无可用原音</span>)}
          </div>
          <blockquote>{segment.transcript || "此片段没有转写文本"}</blockquote>
          {canPlay && segment.playback_available && playingId === segment.id
            ? <SpeakerClipPlayback speakerId={speakerId} segmentId={segment.id} onClose={() => setPlayingId(undefined)} />
            : null}
        </div>;
      })}
    </div>
  </section>;
}
