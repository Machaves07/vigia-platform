/** Los cuatro pasos, siempre a la vista: en qué está cada uno. Solo se abre el que toca o uno hecho. */
import type { ReactNode } from 'react';

import { text } from '@/texts';
import styles from './review.module.css';
import type { Step, StepView } from './steps';

export function StepBar({
  steps,
  shown,
  answer,
  onStep,
}: {
  readonly steps: readonly StepView[];
  readonly shown: Step;
  /** Cómo se respondió, para el primero. */
  readonly answer: string;
  readonly onStep: (step: Step) => void;
}): ReactNode {
  return (
    <div className={styles.steps} role="group" aria-label={text('scr13_steps.steps')}>
      {steps.map(({ step, status, done, open }, index) => (
        <button
          key={step}
          type="button"
          aria-current={step === shown ? 'step' : undefined}
          disabled={!open}
          data-step={step}
          data-status={status}
          data-done={done}
          onClick={() => {
            onStep(step);
          }}
        >
          <span>
            {index + 1}. {text(`scr13_steps.step.${step}`)}
          </span>
          <small>
            {done && <span aria-hidden="true">✓ </span>}
            {status === 'answered' ? answer : text(`scr13_steps.status.${status}`)}
          </small>
        </button>
      ))}
    </div>
  );
}
