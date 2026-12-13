/** Marca de la cabecera (A-140): la cara es decorativa y el nombre accesible lo da el texto. */
import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import face from '@marca/angelia-observa.svg';

import { Brand } from '@/components/Brand/Brand';
import { text } from '@/texts';

describe('Brand', () => {
  it('muestra la cara de @marca sin nombre propio, junto al nombre de la aplicación', () => {
    const { container } = render(<Brand />);
    const images = [...container.querySelectorAll('img')];
    expect(images).toHaveLength(1);
    expect(images[0]?.getAttribute('src')).toBe(face);
    expect(images[0]?.getAttribute('alt')).toBe('');
    expect(container.textContent).toBe(text('common.app_name'));
  });
});
