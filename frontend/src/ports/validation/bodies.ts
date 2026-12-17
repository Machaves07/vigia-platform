/**
 * Los espejos compilados de los cuerpos, en su propia porción (`body-validators`). Son cientos de KB de
 * código que la pantalla de entrada no usa: este archivo solo se importa con `loadBodies`, nunca de
 * forma estática, o volverían al paquete inicial.
 */
export { bodies } from '@/client/validators.js';
