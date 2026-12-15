/**
 * Las ayudas de «¿Pasó de verdad?» para cualquier planta (A-141). Un despliegue puede poner las suyas,
 * por código de zona, en `marca-local/ayudas.ts` (`config/marca.ts`), que git ignora: son de la
 * planta y el repositorio es público. Sin ese archivo valen estas.
 *
 * Los cargos de «¿Quién lo hizo?» (`jobTitles`) también son de la planta: aquí no hay ninguno, y el
 * campo es de texto. Un despliegue los pone así: `jobTitles: ['Mantenimiento', 'Producción', …]`.
 */
import type { Helps } from '@/pages/shared/helps';

export const helps: Helps = {
  common: {
    hint: 'Mira las fotos. Puedo equivocarme, por eso decides tú.',
    confirmed: [
      {
        name: 'Pasaba por la zona',
        sentence: 'Pasaba por la zona con la máquina en marcha.',
        category: 'real_coexistence',
      },
      {
        name: 'Trabajaba dentro',
        sentence: 'Trabajaba dentro de la zona con la máquina en marcha.',
        category: 'real_coexistence',
      },
      {
        name: 'Retiraba material',
        sentence: 'Retiraba material dentro de la zona con la máquina en marcha.',
        category: 'real_coexistence',
      },
      {
        name: 'La protección estaba abierta',
        sentence: 'Se entró a la zona con la protección abierta y la máquina en marcha.',
        category: 'guard_bypassed',
      },
      {
        name: 'No se distingue',
        sentence: 'Se ve a alguien dentro con la máquina en marcha; no se distingue qué hacía.',
        category: 'real_coexistence',
      },
    ],
    false_positive: [
      {
        name: 'Estaba en el borde',
        sentence: 'Los pies están en el borde, sin entrar a la zona.',
        category: 'zone_boundary_error',
      },
      {
        name: 'No había nadie',
        sentence: 'En las fotos no se ve a ninguna persona dentro de la zona.',
        category: 'no_person_present',
      },
      {
        name: 'Era un objeto',
        sentence: 'Lo que se ve es un objeto, no una persona.',
        category: 'object_mistaken_for_person',
      },
      {
        name: 'Reflejo o contraluz',
        sentence: 'Es un reflejo o un contraluz, no una persona dentro.',
        category: 'reflection_or_glare',
      },
      {
        name: 'La señal falló',
        sentence: 'La señal de la máquina no corresponde con lo que se ve en las fotos.',
        category: 'invalid_signal',
      },
    ],
    authorized_operation: [
      {
        name: 'Mantenimiento programado',
        sentence: 'Mantenimiento programado, con permiso vigente.',
        category: 'scheduled_maintenance',
      },
      {
        name: 'Intervención autorizada',
        sentence: 'Intervención autorizada, con permiso vigente.',
        category: 'authorized_intervention',
      },
      {
        name: 'Limpieza o alistamiento',
        sentence: 'Limpieza o alistamiento autorizado, con permiso vigente.',
        category: 'cleaning_or_setup',
      },
    ],
  },
  byZone: {},
};
