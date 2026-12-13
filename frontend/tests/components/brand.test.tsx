/** Marca de la cabecera (A-140): el logo es decorativo y el nombre accesible lo da el texto. */
import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import logo from '@marca/angelia-logo.svg';

import { Brand } from '@/components/Brand/Brand';
import { text } from '@/texts';

describe('Brand', () => {
  it('muestra el logo de @marca sin nombre propio, junto al nombre de la aplicación', () => {
    const { container } = render(<Brand />);
    const images = [...container.querySelectorAll('img')];
    expect(images).toHaveLength(1);
    expect(images[0]?.getAttribute('src')).toBe(logo);
    expect(images[0]?.getAttribute('alt')).toBe('');
    expect(container.textContent).toBe(text('common.app_name'));
  });
});
