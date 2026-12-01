import { useTranslation } from "react-i18next";
import CardPanel from "./CardPanel";
import SidePanel from "./SidePanel";
import { text, useStore } from "./store";
import type { Card } from "./types";

export function badgeState(card: Card): string {
  return card.job ? (card.job.state === "queued" ? "queued" : "running") : card.state;
}

export default function ProjectScreen() {
  const { t } = useTranslation();
  const { project, selected, select } = useStore();
  if (!project) return null;
  const card = project.cards.find((c) => c.id === selected) ?? project.cards[0];
  return (
    <div className="workspace">
      <nav className="cards" aria-label="cards">
        {project.cards.map((c, i) => {
          const s = badgeState(c);
          return (
            <button key={c.id} className={`card-row ${c.id === card.id ? "selected" : ""}`} onClick={() => select(c.id)}>
              <span className="num">{i + 1}</span>
              <span className="grow">
                <span className="title">{text(c.title, c.id)}</span>
                <span className={`badge ${s}`}>{t(`state.${s}`)}</span>
              </span>
              {c.job && <span className="mini-progress"><span style={{ width: `${Math.round(c.job.progress * 100)}%` }} /></span>}
            </button>
          );
        })}
      </nav>
      <CardPanel key={card.id} card={card} />
      <SidePanel />
    </div>
  );
}
