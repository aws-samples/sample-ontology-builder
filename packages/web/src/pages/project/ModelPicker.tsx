import { Check, ChevronDown, Cpu } from 'lucide-react';
import { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { QuestionModel } from '../../lib/questions';

/**
 * The model a question is answered with, picked in the composer: a compact button naming
 * the one picked, opening a short list of the models offered, each with a word on what it
 * is for. Escape, a click outside or a choice close it, the focus back on the button. With
 * one model only there is nothing to pick: not shown.
 */
export function ModelPicker({
  models,
  chosen,
  onChoose,
  disabled = false,
}: {
  models: QuestionModel[];
  chosen: string | undefined;
  onChoose: (id: string) => void;
  disabled?: boolean;
}) {
  const { t } = useTranslation('project');
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const listId = useId();
  useEffect(() => {
    if (!open) return;
    const now = list.current?.querySelector<HTMLButtonElement>('[aria-checked="true"]');
    (now ?? list.current?.querySelector<HTMLButtonElement>('button'))?.focus();
    const close = (event: MouseEvent | KeyboardEvent) => {
      if (
        event instanceof KeyboardEvent
          ? event.key === 'Escape'
          : !box.current?.contains(event.target as Node)
      ) {
        setOpen(false);
        if (event instanceof KeyboardEvent) trigger.current?.focus();
      }
    };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', close);
    return () => {
      document.removeEventListener('mousedown', close);
      document.removeEventListener('keydown', close);
    };
  }, [open]);
  if (models.length < 2) return null;
  const current = models.find((m) => m.id === chosen) ?? models[0];
  return (
    <div className="model-picker" ref={box}>
      <button
        ref={trigger}
        type="button"
        className="composer-chip model-picker-button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        aria-label={t('composer.model', { model: current.label })}
        disabled={disabled}
        onClick={() => setOpen((v) => !v)}
      >
        <Cpu size={12} aria-hidden="true" />
        <span>{current.label}</span>
        <ChevronDown size={12} aria-hidden="true" />
      </button>
      {open && (
        <div
          ref={list}
          id={listId}
          className="model-popover"
          role="menu"
          aria-label={t('composer.models')}
        >
          {models.map((model) => (
            <button
              key={model.id}
              type="button"
              role="menuitemradio"
              aria-checked={model.id === current.id}
              onClick={() => {
                onChoose(model.id);
                setOpen(false);
                trigger.current?.focus();
              }}
            >
              <span>{model.label}</span>
              <small>{t(`composer.modelKind.${model.kind}`)}</small>
              {model.id === current.id && <Check size={14} aria-hidden="true" />}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
