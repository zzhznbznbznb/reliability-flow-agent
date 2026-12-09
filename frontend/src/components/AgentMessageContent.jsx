import { useEffect, useMemo, useRef } from "react";
import DOMPurify from "dompurify";
import { marked } from "marked";

let mermaidSequence = 0;
let mermaidModulePromise;

function escapeAttribute(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll('"', "&quot;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

function escapeCode(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

const renderer = new marked.Renderer();
renderer.code = ({ text, lang }) => {
  if (String(lang || "").trim().toLowerCase() === "mermaid") {
    return `<div class="agent-mermaid" data-source="${escapeAttribute(
      encodeURIComponent(text),
    )}"></div>`;
  }
  const language = lang ? ` class="language-${escapeAttribute(lang)}"` : "";
  return `<pre><code${language}>${escapeCode(text)}</code></pre>`;
};

marked.setOptions({
  breaks: true,
  gfm: true,
});

function markdownHtml(text) {
  const raw = marked.parse(text || "", { renderer });
  return DOMPurify.sanitize(raw, {
    ADD_ATTR: ["data-source", "target", "rel"],
  });
}

async function loadMermaid() {
  if (!mermaidModulePromise) {
    mermaidModulePromise = import("mermaid").then(({ default: module }) => {
      module.initialize({
        startOnLoad: false,
        securityLevel: "strict",
        theme: "neutral",
      });
      return module;
    });
  }
  return mermaidModulePromise;
}

export default function AgentMessageContent({ text, streaming = false }) {
  const rootRef = useRef(null);
  const html = useMemo(() => markdownHtml(text), [text]);

  useEffect(() => {
    if (streaming || !rootRef.current) return undefined;
    const diagrams = Array.from(
      rootRef.current.querySelectorAll(".agent-mermaid"),
    );
    if (diagrams.length === 0) return undefined;

    let cancelled = false;
    loadMermaid().then((module) => {
      diagrams.forEach(async (container) => {
        const encoded = container.getAttribute("data-source") || "";
        const source = decodeURIComponent(encoded);
        const id = `agent-mermaid-${++mermaidSequence}`;
        try {
          const rendered = await module.render(id, source);
          if (cancelled) return;
          container.innerHTML = rendered.svg;
          rendered.bindFunctions?.(container);
        } catch (error) {
          if (cancelled) return;
          container.classList.add("agent-mermaid-error");
          container.textContent = `Mermaid 渲染失败：${error.message || "语法错误"}`;
          const sourceBlock = document.createElement("pre");
          sourceBlock.className = "agent-mermaid-source";
          sourceBlock.textContent = source;
          container.append(sourceBlock);
        }
      });
    }).catch((error) => {
      diagrams.forEach((container) => {
        if (cancelled) return;
        container.classList.add("agent-mermaid-error");
        container.textContent = `Mermaid 模块加载失败：${error.message || "未知错误"}`;
      });
    });

    return () => {
      cancelled = true;
    };
  }, [html, streaming]);

  return <div ref={rootRef} className="agent-markdown" dangerouslySetInnerHTML={{ __html: html }} />;
}
