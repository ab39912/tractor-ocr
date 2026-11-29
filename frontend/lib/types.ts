export type Source = {
  id: string;
  model: string;
  manual_id: string;
  heading: string;
  pages: number[];
  score: number;
};

export type ManualOption = { manual_id: string; label: string; category: string };

export type StreamEvent =
  | { type: "meta"; mode: string; manual_id: string | null; needs_model: boolean; sources: Source[] }
  | { type: "delta"; text: string }
  | { type: "done" };

export type Message = {
  id: string;
  role: "user" | "assistant";
  content: string;
  question?: string; // for assistant messages: the question it answers (used by feedback)
  sources?: Source[];
  manualId?: string | null;
  mode?: string;
  pending?: boolean;
  error?: string;
  rating?: "up" | "down";
};
