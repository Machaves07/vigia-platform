"""El catálogo del contrato v1.6.0 **congelado** (TASK-616; BR-NUC-52, como VIG-457 y TASK-593).

``catalog_version_published`` guarda el sobre firmado del catálogo tal como lo define el contrato.
Las versiones 3 y 4 del tipo se persistieron en ``ledger.record_type`` con el ``ZoneCatalog`` de
v1.6.0, y la 2 con piezas suyas (señales y estándares). v1.7.0 amplía ``SignalDeclaration``
(``analog_threshold``, ``hold_ms``) y los predicados (``guard_conditions`` de hasta 2, la forma
nueva de ``guard_bypass``): si esas versiones siguieran el contrato vigente, una base anterior no
arrancaría (``RegistryStartupError``).

``declared_standard`` y ``zone_catalog`` son copias **exactas** de los modelos generados de
``vigia-contracts`` ``v1.6.0`` (mismos nombres de ``$defs``, documentación y restricciones); solo
cambia la importación de ``DeclaredStandard`` para que apunte a la copia. ``common`` y
``enumerations`` no cambiaron de v1.6.0 a v1.7.0 y se toman del contrato vigente. Las pruebas de
``tests/unit/test_record_types_frozen_v1_5.py`` y ``test_record_types_frozen_v1_6.py`` comparan los
esquemas con los que persistió la plataforma.

Sirven solo para **presentar** registros históricos; los escritores escriben la última versión.
"""
