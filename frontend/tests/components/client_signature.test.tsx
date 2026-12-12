/** Firma del cliente en el acceso: la pone la marca del despliegue, con su nombre accesible. */
import { render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';

import { AuthFrame } from '@/pages/scr01/login/AuthFrame';

vi.mock('@marca/cliente', () => ({
  clientSignature: { src: '/firma-sintetica.png', name: 'Cliente sintético' },
}));

it('con marca de despliegue, el acceso lleva la firma del cliente', () => {
  render(
    <AuthFrame labelledBy="titulo">
      <h1 id="titulo">Acceso</h1>
    </AuthFrame>,
  );
  expect(screen.getByRole('img', { name: 'Cliente sintético' }).getAttribute('src')).toBe(
    '/firma-sintetica.png',
  );
});
