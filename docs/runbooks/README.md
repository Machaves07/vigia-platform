# Runbooks de operación de `vigia-platform`

**Unidades**: U-02, U-03, U-04 y U-05 · **Tareas**: TASK-152 (VIG-97), TASK-236 (VIG-172), TASK-334 (VIG-250) y TASK-458 (VIG-331) · **Requisitos**: RESILIENCY-11 y 13, NFR-NUC-12, NFR-NUC-50, NFR-GOB-65, NFR-GOB-21, NFR-GOB-48, NFR-LAZ-39 y 42, y NFR-APP-29, 40 y 41.
**Diseño**: `plataforma-nucleo/infrastructure-design/deployment-architecture.md` §6, `plataforma-gobernanza-flota/infrastructure-design/deployment-architecture.md` §6 `plataforma-lazo-acreditacion/infrastructure-design/deployment-architecture.md` §6 y `plataforma-aplicacion/infrastructure-design/deployment-architecture.md` §6, y sus notas fechadas del 2026-09-23, en `aidlc-docs/` del espacio de trabajo de Vigía, fuera de este repositorio. La adenda `docs/decisions/adenda-al-diseno.md` del plan manda donde difieran.

Estos procedimientos se escriben antes del incidente para que el dueño los ejecute sin reconstruirlos. Cada runbook de U-02 tiene tres secciones fijas: **Pasos**, **Validación posterior** y **Comunicación**. Los de U-03 (prefijo `u03-`), U-04 (prefijo `u04-`, numerados 7.1 a 7.6 a continuación de los de U-02 y U-03) y U-05 (prefijo `u05-`, numerados 6.1 a 6.4 como en su diseño) añaden **Disparador**, **Vuelta atrás** y **Estado en el código**, y cada uno se cita desde la alarma que lo dispara: en U-04, la descripción de cada alarma de `infra/stacks/loop.py` nombra su runbook. Los nombres de recursos, alarmas, métricas y órdenes son los del código de este repositorio (`infra/`, `backend/`, `.github/`), no los del diseño cuando difieren. Cada diferencia está anotada en la sección «Estado en el código» del runbook.

Los cinco runbooks de código de NFR-GOB-65 se reparten así: **revocar un nodo** y **reemplazar un nodo averiado** con 6.1 de U-03; **regenerar y publicar la lista de revocación** con 6.2 de U-03; **reabrir una sesión de walk-test incompleta** con 6.4 de U-03; **reprocesar una alarma atascada** con [6.3 de U-02](6.3-dead-letter-replay.md), que U-03 no duplica. El conteo de clips huérfanos (6.3 de U-03) no tiene runbook de código propio: es verificación y conteo.

## Índice

| Runbook | Cuándo | Frecuencia |
|---|---|---|
| [6.1 Restauración de prueba trimestral](6.1-quarterly-restore-drill.md) | Ensayo de copia y restauración (DR-NUC-01 a 03) | Trimestral; alarma `vigia-restore-drill-overdue` a los 100 días |
| [6.2 Conmutación y vuelta](6.2-failover-and-failback.md) | Conmutación de la base o zona de disponibilidad caída (DR-NUC-04) | Ante el evento |
| [6.3 Reproceso de la cola muerta](6.3-dead-letter-replay.md) | Alarma `vigia-dead-letter-created` | Ante la alarma |
| [6.4 Rotación de claves](6.4-key-rotation.md) | Claves Ed25519 de firma y raíz de `vigia-node-ca` | Anual (firma), cada 10 años o ante compromiso (raíz) |
| [6.5 Archivado y restauración de auditoría](6.5-audit-archive-and-restore.md) | Archivado mensual y restauración para investigación | Mensual (automático) y bajo petición |
| [6.6 Rotación de la contraseña de la base](6.6-database-password-rotation.md) | Rotación automática o sospecha de compromiso | Cada 30 días (automática) o ante sospecha |
| [U-03 6.1 Rotación forzada de la credencial de un nodo](u03-6.1-forced-credential-rotation.md) | Revocar un nodo, reemplazar un equipo averiado o alarma de flota `certificate_expiring` (NFR-GOB-65) | Ante el evento |
| [U-03 6.2 Regeneración y publicación de la lista de revocación](u03-6.2-revocation-list-publication.md) | Alarmas `revocation-list-publish-failed` y `revocation-list-expiring`; tras una restauración (NFR-GOB-21) | Ante la alarma o la restauración |
| [U-03 6.3 Verificación y conteo de clips huérfanos](u03-6.3-orphan-clips.md) | Alarma de flota `orphan_clips_growing` o revisión de R5 (NFR-GOB-65) | Ante la alarma o el crecimiento sostenido |
| [U-03 6.4 Reapertura de una sesión de walk-test incompleta](u03-6.4-walk-test-session-reopen.md) | Sesión `incomplete` por `expire_walk_test_sessions` a los 7 días (NFR-GOB-65) | Bajo petición del coordinador |
| [U-04 7.1 Reconstrucción de la proyección del lazo por planta](u04-7.1-loop-projection-rebuild.md) | Alarmas `loop-projection-divergence` y `periodic-task-stale-verify-loop-projection`; restauración de la base (DR-LAZ-01 y 02) | Ante la alarma o la restauración |
| [U-04 7.2 Reproceso de las colas muertas del lazo](u04-7.2-dead-letter-replay.md) | Camino A: alarma `loop-dead-letter`. Camino B: alarmas `email-events-dlq`, `email-events-queue-age` y `periodic-task-stale-email-delivery-events-poll` (DR-LAZ-03) | Ante la alarma |
| [U-04 7.3 Objeto perdido de `closure/` o volumen de paquete](u04-7.3-lost-closure-object.md) | Adjunto de cierre ilegible o volumen ausente (DR-LAZ-04) | Ante el evento |
| [U-04 7.4 Rotación de la clave del proveedor del asistente](u04-7.4-assistant-key-rotation.md) | Rotación planificada o compromiso; alarmas `assistant-unavailable`, `assistant-token-budget` y `assistant-rate-margin` | Manual, ante el evento o la alarma |
| [U-04 7.5 Arenero, cuotas y reputación del correo](u04-7.5-email-sandbox-and-reputation.md) | Parte A: antes del primer despliegue. Parte B: alarmas `email-bounce-rate`, `email-complaint-rate`, sus informativas y `email-send-quota-high` | Una vez (A); ante la alarma (B) |
| [U-04 7.6 Exportación atascada o fallida](u04-7.6-export-stuck-or-failed.md) | Alarmas `export-stuck`, `export-failed` y `periodic-task-stale-monthly-package` | Ante la alarma |
| [U-05 6.1 La aplicación no carga](u05-6.1-la-aplicacion-no-carga.md) | Alarma `vigia-app-index-unhealthy` o comprobación de despliegue nº 9 en rojo | Ante la alarma |
| [U-05 6.2 La versión nueva no aparece en una planta](u05-6.2-version-nueva-no-aparece.md) | Una planta sigue viendo la versión anterior tras un release | Ante el reporte |
| [U-05 6.3 El cortafuegos bloquea a una planta](u05-6.3-cortafuegos-bloquea-una-planta.md) | Alarmas `waf-rate-blocked` y `waf-blocked-spike`; errores sin código de correlación en una planta | Ante la alarma o el reporte |
| [U-05 6.4 La política de contenido bloquea un recurso](u05-6.4-politica-de-contenido-bloquea.md) | Comprobación nº 8 en rojo; clips, subidas o pantallas bloqueados en el navegador | Ante el evento |
| [Soporte U-05: el código de correlación](u05-soporte-correlation-id.md) | Una persona reporta un error con su código (NFR-APP-41); por qué las alertas viven en el servidor y la interfaz no instrumenta (NFR-APP-29 y 40) | Ante el reporte |
| [Salud de lectura de la proyección del lazo](loop-projection-read-health.md) | Bandeja que declara una planta restaurada sin reconstruir (VIG-273) | Referencia de 7.1 |
| [Métricas de U-04](u04-metrics.md) y [registro de U-04](u04-registration.md) | Nombres de métricas, tareas, consumidores y órdenes de U-04 | Referencia |
| [Contingencia de subparticionado](subpartitioning-contingency.md) | La volumetría nocturna supera los 300 ms en la lista mayor (PAT-NUC-ESC-01) | Solo si la medición lo exige |
| [Recuperación de una cadena rota](broken-chain-recovery.md) | Alarma `vigia-integrity-compromised` (BR-NUC-58) | Ante la alarma |
| [Pruebas con la base en otra fecha](clock-shifted-database-tests.md) | Código sensible al reloj (retro 15 de `AGENTS.md`) | En la tarea que lo toque |
| [Traslado de la pila `vigia-datasets`](traslado-vigia-datasets.md) | Primer despliegue (TASK-150, VIG-28) | Una vez |

Las alarmas de U-04 sin runbook propio son las `periodic-task-stale-*` de `evaluate_deadlines`, `review_reminders`, `unclosable_review_due`, `interim_control_review_due`, `metrics_materialize`, `adoption_check`, `episode_time_in_zone`, `email_grouping` y `digest_weekly`: su descripción remite a los registros de `vigia-worker`. Todas sus tareas son idempotentes y se ponen al día solas tras una caída (PR-LAZ-48, [registro de U-04](u04-registration.md#verificación)).

## Reglas comunes

- **Identidad.** Todo runbook se ejecuta con la identidad administrativa del dueño con segundo factor, nunca con `vigia-deploy`. Los que leen evidencias o archivos asumen además el rol `vigia-restore`, que exige segundo factor y dura como máximo 4 horas.
- **Registro.** Cada ejecución queda en `shared-infrastructure.md` §6 del espacio de trabajo con fecha, runbook, resultado y enlace a las salidas. Los runbooks que escriben en la plataforma dejan además su rastro en la auditoría de la organización proveedora.
- **Datos.** Nunca se copian evidencias, registros ni salidas con datos de una planta a un repositorio, a un ticket ni a un prompt. Las consultas para una investigación se entregan por el canal que pida el cliente, no por correo con adjuntos.
- **Sin AWS por ahora (adenda A-47).** U-02 se cierra sin cuenta de AWS y el primer despliegue (TASK-154, VIG-98) está diferido. Estos runbooks quedan listos para ese momento; hasta entonces solo se ensaya lo que corre en local (FS-NUC-10 en `nightly.yml`, `vigia-admin --dry-run` con el entorno de `docker-compose.yml`).

## Cómo lanzar `vigia-admin` y `vigia-migrate` en un despliegue

Las órdenes administrativas corren como **tareas puntuales de ECS** con las definiciones `vigia-admin` y `vigia-migrate` de la pila `vigia-compute`, en las subredes de aplicación y con el grupo `sg-tasks`. El mismo guion que usa `release.yml` las lanza y espera a que terminen:

```text
# desde la raíz del repositorio, con el perfil de AWS de la identidad administrativa
python .github/scripts/staging.py run-task --environment pilot --task admin -- vigia-admin <orden> [opciones]
python .github/scripts/staging.py run-task --environment pilot --task migrate                    # alembic upgrade head
```

- El guion lee las salidas `ClusterName`, `AdminTaskDefinition`, `MigrateTaskDefinition`, `AppSubnets` y `OneOffSecurityGroup` de `vigia-compute`, lanza `aws ecs run-task` con la orden sustituida, espera hasta 1 hora y falla si el contenedor no termina con 0.
- La salida de `vigia-admin` es **una línea JSON** con identificadores, en el grupo de registros `/vigia/pilot/admin`. Nunca lleva enlaces ni contraseñas; el enlace de una invitación va al secreto de un solo uso `vigia/pilot/bootstrap/invitation`.
- Códigos de salida: `0` hecho, `1` configuración o error inesperado, `2` uso incorrecto, `3` sin confirmación, `4` rechazo de la operación, `5` dependencia no disponible (reintentable).
- Las órdenes con confirmación (`bootstrap`, `create-organization`, `rotate-node-ca`) necesitan `--yes` en una tarea sin consola. Antes de la ejecución real, lanza la misma orden con `--dry-run`: valida y muestra lo que haría sin escribir nada.
- Todas las órdenes salvo `bootstrap` y `restore-audit-partition` piden `--operator <UUID>`, el `platform_operator` activo que ejecuta la orden. Todas salvo un `bootstrap` nuevo (sin `--resume`), incluida `restore-audit-partition`, piden la variable `VIGIA_PROVIDER_ORGANIZATION_ID`.

### Estado en el código (común)

- **Raíz de composición (VIG-137, A-52).** `vigia-api`, `vigia-worker` y `vigia-admin` reciben sus dependencias de `backend/src/vigia_platform/shared/runtime/`. `infra/stacks/compute.py` fija `VIGIA_API_RUNTIME`, `VIGIA_WORKER_RUNTIME` y `VIGIA_ADMIN_RUNTIME`, y además `VIGIA_PUBLIC_ORIGIN` en la API y en `vigia-admin`.
  - La raíz lee la credencial de `vigia_app` del secreto de `VIGIA_DB_APP_SECRET`, sin contraseñas en variables.
  - Si falta una variable o el secreto no existe, la API y el worker salen con código 3, y `vigia-admin` con 1 y `config_invalid`. La salida de errores nombra la variable, nunca su valor.
- **`VIGIA_PROVIDER_ORGANIZATION_ID` llega con un contexto de CDK.** La API y el worker la exigen, igual que `vigia-admin`. La organización proveedora no existe hasta `vigia-admin bootstrap`, así que la variable entra en las tres definiciones de tarea solo con `--context provider_organization_id=<UUID que imprime bootstrap>`. Sin ese contexto, la API y el worker no arrancan. El orden de pasos lo fija el primer despliegue (VIG-98).
- **Precondiciones del primer despliegue que deja la raíz** (VIG-98):
  - la imagen no trae `resources/pwned-top100k.txt`: la API no arranca sin ese respaldo (`VIGIA_BREACH_LIST_PATH`);
  - la imagen no trae el certificado raíz de RDS. Con `PGSSLMODE=verify-full`, que es el valor por defecto, hace falta `PGSSLROOTCERT`.
- `staging.py run-task` acepta `--environment pilot` o `staging-<n>`. Una instancia dedicada (`instance=<cliente>`) todavía no tiene entrada en el guion.

## Modalidades de la infraestructura (A-147)

Dos valores de contexto de `infra/cdk.json` deciden la forma del despliegue. Ninguno cambia una garantía: cifrado, copias de 35 días y mensual, bloqueo de evidencias y auditoría, base sin acceso público y cortafuegos son los mismos. `infra/tests/test_capacity.py` compara las dos plantillas y falla si cambia algo que no esté declarado.

| Contexto | Valores | Qué cambia |
|---|---|---|
| `capacity` | `economy` (por defecto) o `full` | `economy`: base `db.t4g.small` sin réplica y con 20 GB, una copia de `vigia-api`, `vigia-worker` con la mitad, sin puntos privados de interfaz, solo las alarmas de `stacks/alarms.py` y sin trazas. `full`: la del diseño. Los valores están en `infra/config/pilot.py` |
| `nodes_entry` | `dedicated` (por defecto) o `shared` | `dedicated`: dos balanceadores, los dos en 443. `shared`: uno solo, con los nodos en 8443 y la misma autenticación mutua. La red de la planta tiene que dejar salir por 8443 |

- **Volver a la completa:** pon `capacity` en `full` y despliega. La réplica y la clase de la base cambian con una interrupción breve. El disco crece, pero RDS no lo reduce: pasar a `full` lo deja en 100 GB para siempre.
- **Cambiar `nodes_entry` con nodos dados de alta** exige darlos de alta otra vez: la dirección, con su puerto, se entrega en el alta.
- **Caída en `economy`:** la consola y los avisos paran hasta que vuelva la base, con la [restauración](6.2-failover-and-failback.md) si hace falta. Los nodos siguen guardando y reenvían después; ese tiempo cuenta como no observado.
- **Sin métricas de latencia ni trazas**, una lentitud se investiga con los registros o volviendo a `full` unos días.

## Desde cuándo cuenta una zona (A-152)

```sh
vigia-admin zone-counts-from --organization "$ORG_ID" --zone "$ZONE_ID" --from AAAA-MM-DD --operator "$OPERATOR_ID" --dry-run
```

- **Siempre un día 1:** los informes son por meses enteros. La orden y la base rechazan otro día.
- Sin `--dry-run`, enseña la fecha que había, pide el código de la zona y la guarda. Queda en la auditoría de la proveedora (`zone_counts_from_changed`).
- **Fíjala antes de que llegue.** Hasta ese día nada cambia, con una excepción: desde que la pones, el informe mensual ya no genera ningún mes anterior al de la fecha.
- **Aplazarla** no sella nada: el primer informe pasa a ser el del mes nuevo.
- **Adelantarla o quitarla** (`--clear`) puede sellar meses en la próxima pasada, la de las 04:00 UTC, y un informe sellado no se rehace. La orden los enumera antes de preguntar y en `will_seal`. Mírala primero con `--dry-run`.
- **Quitar una fecha que ya llegó** exige además `--clear-started`: lo del ensayo vuelve a Pendientes, a los avisos y a las cifras.
- Se corrige las veces que haga falta mientras no haya un informe sellado de ese mes o de uno posterior; después responde `month_sealed`.
- No la cambies hacia las 04:00 UTC, mientras se componen los informes.

**Qué es del ensayo.** Un caso que pasó **y** llegó a la plataforma antes de la fecha. Ante la duda, cuenta: el que manda hoy un nodo con el reloj atrasado y el de una ventana unipersonal que cruza la medianoche están en Pendientes y avisan. Lo que se agrupa por día o por mes va por el día del hecho, así que esos casos se ven en su día. El turno de noche que empieza el último día del mes es de ese día, aunque termine el 1: en Indicadores no suma.

**Peligro al volver a la imagen anterior.** No conoce la fecha: lo del ensayo vuelve a contar y su tarea de las 04:00 UTC **sella el mes del ensayo si ya terminó**. Un mes sellado no se rehace. Si hay que volver atrás después de la fecha, para `vigia-worker` antes de las 04:00 UTC y no lo arranques con esa imagen.

## Recalcular el indicador de exposición (A-153)

La exposición de un episodio es su **tiempo en zona**: de la primera a la última detección, sin la espera de cierre del catálogo (`episode.grouping_window_ms` de la versión vigente al cierre). El indicador suma la unión de esos ratos por zona, así que dos hallazgos del mismo tramo cuentan una vez.

- **El mes en curso** se recalcula solo en la primera consulta tras instalar la versión: la regla entra en la huella del cálculo (`exposure-v3` desde A-154 E2, `exposure-v4` desde E4).
- **`exposure-v3` (A-154)** no cambia los totales de confirmados y pendientes: el mensual pliega la serie única por minuto de la zona y la distribución horaria reparte cada rato por la hora en que pasó, no por la hora en que empezó su episodio. Un mes terminado conserva el reparto anterior hasta que se recalcule con la orden de abajo.
- **`exposure-v4` (A-154, E4; R-EXP-9)** tampoco cambia los totales. Solo en una zona unipersonal, los cubos del mes pasan a ser las ventanas de la cuadrícula única (`GRID_ORIGIN`, las mismas con que la lista y el detalle presentan cada caso), con el minuto del día de la planta en que empieza cada una, y no ventanas contadas desde la medianoche local. Con ventanas de 60 minutos y un huso de horas enteras no cambia nada.
- **Un mes ya terminado** está materializado y se sirve tal cual. Para pasarlo a la regla nueva:

```sh
vigia-admin recompute-exposure --organization "$ORG_ID" --zone "$ZONE_ID" --operator "$OPERATOR_ID" --dry-run
```

- Sin `--period AAAA-MM`, recorre todos los meses guardados de la zona. Con `--dry-run` enseña, mes a mes, la cifra que había (`before`) y la que quedaría (`after`), y no escribe nada.
- Sin `--dry-run`, pide el código de la zona, deja `exposure_recomputed` en la auditoría de la proveedora y guarda las cifras nuevas. Repetirla deja lo mismo.
- **Un mes con el informe mensual generándose o sellado no se toca** (`generating`, `sealed`): su cifra ya está, o va a estar, en el informe. Si el informe empieza mientras corre la orden, el guardado lo ve en la misma sentencia y el mes sale `report_locked`, sin cambios. Un informe `failed` no bloquea.
- Un mes que hoy no es calculable (sin señal dura) sale `not_computable`. La auditoría lleva solo los meses que se van a escribir, y solo esos se recalculan otra vez al confirmar.
- El recálculo solo cambia la fila del indicador. El expediente, los informes sellados y la exportación quedan igual.

**Cifra aproximada.** Un cierre normal exige que la zona siga observable toda la espera. Hay dos casos en que el nodo cierra sin esperar: si la zona se perdió en la espera o hasta 1 s después del cierre, o si salió de productivo. Salir de productivo la plataforma lo ve como «zona no activa» desde la hora de la compuerta, y el nodo lo aplica después, con su latido. En los dos casos no se resta la espera y el detalle del hallazgo marca `time_in_zone_approximate`. Lo mismo si no había versión del catálogo vigente al cierre o si no se pudo leer la cobertura. La falta de comunicación y la zona degradada no cuentan: el nodo sigue y cierra con su espera.

**Límite: el nodo tarda en adoptar un catálogo nuevo.** La espera es la de la versión del catálogo vigente en la plataforma al cierre. El nodo adopta una versión nueva con su latido, unos segundos o minutos después de publicarla. Un episodio que cierra en ese rato se calcula con la espera nueva aunque el nodo usara la anterior. Si la nueva es más larga que el episodio, la cifra sale aproximada y sin restar. Si no, la diferencia es como mucho la diferencia entre las dos esperas. La fase 2 de A-153, en la que el nodo manda la última detección, lo resuelve.

## Comprobar que la exposición cuadra (A-154)

`vigia-admin check-exposure-coherence` compara, por zona y día local cerrado, la exposición de referencia (la serie única por minuto, con los mismos insumos que el indicador mensual) con lo que la plataforma calcula o guarda: el indicador mensual y su instantánea, el día y las horas de Métricas, el día y los turnos de Proceso, y la cifra de cada observación en las listas. Compara en milisegundos exactos, sin tolerancia.

```sh
vigia-admin check-exposure-coherence --from 2027-01-01 --to 2027-01-31 --organization "$ORG_ID" [--zone "$ZONE_ID"] [--json]
```

- **Solo lee.** Todas sus transacciones son `READ ONLY`, no deja auditoría y no pide `--operator`. Se puede correr con la plataforma en marcha. Las lecturas no comparten una instantánea: si una cifra cambia mientras corre (por ejemplo, una reclasificación), repítela.
- **Sin `--organization`** recorre todas las organizaciones activas; `--zone` pide `--organization`. Un año como mucho por corrida.
- **Códigos de salida**: 0 si todo cuadra, 1 si algo no cuadra (es un fallo de producto: R-EXP-14) y 2 si falta un insumo (zona inexistente, cobertura o compuerta no disponibles, ningún día cerrado) o el uso no es válido. Con discrepancias y un insumo que falta, sale 1.
- Cada discrepancia dice la zona, el día o el mes, la comprobación (C1 a C14), la vista, lo esperado, lo encontrado y la diferencia en ms, y qué entrega de A-154 la cierra. Desde E4, C7 compara en las listas también lo que aporta cada observación, y C8, la fila guardada de cada episodio (`tiempo_en_zona_guardado`): su versión de la regla, lo que aporta y su riesgo controlado. Lo visto con la máquina en marcha (A-139) sale aparte, en `seen_running_ms`. Hasta E7, las vistas que aún lo enseñan como exposición salen como discrepancias medidas.
- Un mes con su informe mensual **sellado** se informa en `sealed` y no hace fallar la orden.

## Rellenar el tiempo en zona de cada episodio (A-154, E4)

`loop.episode_time_in_zone` guarda, por episodio, su tiempo en zona y lo que aporta a la exposición. La llena sola la tarea `episode_time_in_zone` cada 15 minutos con lo que cambia, pero **no recorre lo antiguo**: tras instalar la migración `laz_0057`, lo ya guardado se rellena una vez con esta orden. Mientras falta la fila, las listas calculan el tiempo en zona al vuelo (marcado aproximado) y dicen «por calcular» lo que aporta.

```sh
vigia-admin backfill-episode-time-in-zone --organization "$ORG_ID" [--zone "$ZONE_ID"] --operator "$OPERATOR_ID" --dry-run
```

- **En seco** (`--dry-run`) dice, zona a zona, cuántas filas insertaría (`inserted`), reescribiría (`updated`) o dejaría igual (`unchanged`), y los meses que no pudo leer (`missing`). No escribe la tabla ni deja `episode_time_in_zone_backfilled`, pero **sí lee la cobertura** de cada mes como el cálculo normal, y esa lectura deja su `coverage_read` en la auditoría.
- **Sin `--dry-run`** pide escribir «rellenar» (o `--yes`), deja `episode_time_in_zone_backfilled` en la auditoría de la proveedora **antes** de escribir y guarda lo que falta o cambió. Recorre todos los meses de cada zona, desde su alta, con el mismo cálculo que el indicador mensual.
- **Idempotente**: repetirla da `inserted: 0` y `updated: 0`. Un cálculo más viejo nunca pisa uno más reciente del trabajador, así que se puede correr con la plataforma en marcha.
- Solo escribe esa tabla. El expediente, el indicador mensual, los informes sellados y la exportación quedan igual. Cada mes leído deja su lectura de cobertura auditada, como `recompute-exposure`.
- Si un mes de una zona no se puede leer (cobertura o compuerta), esa zona sale con `missing` y no se escribe. Las demás sí. Repite la orden cuando el insumo vuelva.

**Instalarla en una base viva, con el dueño:**

1. Copia de la base y, si hace falta, ensayo en una copia.
2. `vigia-migrate` hasta `laz_0057` (solo crea la tabla; con `lock_timeout` de 5 s, si una transacción retiene `identity.zone`, falla entera y se repite).
3. Desplegar la imagen que la usa (`MINIMUM_SCHEMA_VERSION` 57) y comprobar que `vigia-worker` registra la tarea `episode_time_in_zone`.
4. `vigia-admin check-exposure-coherence … --json` antes de rellenar, para tener la línea base.
5. El relleno, primero con `--dry-run` y después sin él, organización por organización.
6. Repetir el relleno: tiene que dar 0 insertadas y 0 reescritas.
7. `check-exposure-coherence` otra vez: C7 de las listas y C8 de las filas tienen que cuadrar.

**Vuelta atrás.** Redesplegar la imagen anterior: no conoce la tabla y las listas vuelven a la cifra de antes. La tabla se queda, sin uso.

## Firmante de `vigia-node-ca` por archivo (solo integración)

El entorno de integración (A-76 D3) no tiene KMS persistente: LocalStack comunitario recrea sus claves en cada reinicio. Allí la clave de la autoridad vive en un archivo `0600`, con `VIGIA_NODE_CA_BACKEND=file`, `VIGIA_NODE_CA_KEY_FILE=/ruta/node-ca.pem` y `VIGIA_NODE_CA_KEY_ARN=file:node-ca` (TASK-543). Fuera de `VIGIA_ENVIRONMENT` `local` o `integration` el proceso no arranca: `node_ca_backend_forbidden`. En producción sigue valiendo que la clave privada nunca existe fuera de KMS.

- **Primera instalación (A-89):** `vigia-admin bootstrap --first-install` crea la clave si no existe, al firmar la raíz, y nunca sobrescribe una existente; `--dry-run` no escribe. Sin la marca, si la clave no existe, la orden falla con `node_ca_invalid` y no escribe nada, también con el depósito vacío. `vigia-api` y `vigia-worker` nunca la crean: sin archivo no quedan listos.
- Rotación (D-6): `vigia-admin rotate-node-ca --new-key-id file:node-ca-2` crea `node-ca-2.pem` junto a la vigente y publica el paquete de dos raíces, como [6.4](6.4-key-rotation.md). La clave vigente tiene que existir: con el volumen vacío la orden falla con `node_ca_invalid` y no escribe nada. Monta el volumen antes de rotar.
- La copia de la clave es responsabilidad del dueño del entorno: es el archivo de un solo punto. Sin él hay que dar de alta de nuevo todos los nodos.
- **Tras reiniciar LocalStack,** el depósito pierde `ca/root.pem`. Repite `vigia-admin bootstrap --resume --publish-root`, **sin** `--first-install`: publica una raíz de la misma clave y con el mismo nombre, así que los certificados ya emitidos siguen validando. Si falla con `node_ca_invalid`, el volumen de la clave no está montado: arréglalo, no uses la marca. Un reinicio también pierde los secretos y la clave de `vigia-secrets`, que hay que recrear antes.
- **Si se pierde la clave,** volver a crearla con la marca es una decisión deliberada: es otra autoridad y hay que registrar de nuevo todos los nodos.
