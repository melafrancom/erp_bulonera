# Arquitectura de Base de Datos — BULONERA ERP

Este documento describe la persistencia del ERP a nivel de dominio y las convenciones que afectan a los datos. El mapa de entidades y relaciones está en [`FULL_DATABASE_ER_DIAGRAM.md`](FULL_DATABASE_ER_DIAGRAM.md). Para el estado operativo vigente prevalece [`PROJECT_BRAIN.md`](PROJECT_BRAIN.md); para reglas comerciales o fiscales, consulta [`enterprise-context`](.agents/skills/enterprise-context/SKILL.md).

## Alcance y vigencia

La descripción se contrasta con las clases de modelo y relaciones declaradas en el repositorio. **No es una introspección de la base de datos productiva** y no demuestra por sí sola que se hayan aplicado todas las migraciones. Para conocer el esquema desplegado, deben contrastarse modelos, migraciones y la base correspondiente siguiendo [`docker-environment`](.agents/skills/docker-environment/SKILL.md) y las reglas operativas de [`SecurityChecklist.md`](SecurityChecklist.md).

El ERD incluye las entidades concretas de las aplicaciones propias y sus relaciones declaradas; no despliega en el diagrama los campos heredados comunes de auditoría ni todas las tablas internas de Django. Los campos mostrados en el ERD son una selección para facilitar la lectura, no un inventario íntegro de columnas.

## Motor y topología

| Entorno | Motor y ubicación | Base |
|---|---|---|
| Desarrollo local | MariaDB en el servicio Docker Compose `db`; puerto publicado en el host `3307`. | Base local configurada por el entorno de desarrollo. |
| Producción | MariaDB 10.11 nativo en el VPS; el contenedor `web` se conecta al host mediante `host-gateway:3306`. | `erp_db`, aislada de la base de BULONERA WEB. |

La referencia del proyecto es MariaDB con InnoDB y `utf8mb4_spanish_ci`; los detalles de conexión y las credenciales se administran mediante configuración del entorno y no deben copiarse a documentación o prompts. Redis no es una base de datos relacional: se usa por separado para caché y tareas asíncronas.

## Dominios de persistencia

| Dominio | Aplicaciones y entidades principales | Responsabilidad |
|---|---|---|
| Identidad, auditoría y espacio de trabajo | `core`, `common`, `workspace` | Usuarios y permisos, registros de auditoría, preferencias, notificaciones, notas, tareas y eventos personales. |
| Clientes y catálogo | `customers`, `products`, `suppliers` | Clientes y segmentos, productos y clasificación, listas de precios, imágenes, proveedores y etiquetas. |
| Operación comercial | `sales`, `inventory` | Presupuestos, ventas, renglones, conversiones, movimientos de stock y conteos físicos. |
| Cobros y fiscalidad | `payments`, `bills`, `afip` | Pagos y sus imputaciones, facturas y renglones, comprobantes ARCA, configuración, tokens y registros de integración. |
| Gestión y reportes | `expenses`, `reports` | Gastos y categorías; snapshots persistidos de reportes financieros. |

## Convenciones de persistencia

### Modelos base y auditoría

`common.models.BaseModel` es abstracto y combina marcas temporales (`created_at`, `updated_at`), autoría (`created_by`, `updated_by`) y eliminación lógica (`is_active`, `activated_at`, `deleted_at`, `deleted_by`). La mayoría de las entidades de negocio lo hereda, pero no todas: por ejemplo, `AuditLog`, `FinancialSnapshot` y modelos de integración de `afip` declaran su propia base. Verifica cada modelo antes de asumir herencia o campos.

La eliminación lógica afecta al manager predeterminado de `BaseModel`; el manager `all_objects` permite acceso que incluye registros eliminados. Esto no equivale a una política de retención o purga física: no infieras una política de borrado más allá del comportamiento implementado.

`AuditLog` usa `ContentType` y `object_id` junto con `GenericForeignKey` para apuntar a objetos heterogéneos. Esa asociación polimórfica no es una clave foránea SQL directa al modelo auditado.

### Integridad y relaciones de dominio

- Los importes y precios de dominio se representan con `DecimalField`; no deben modelarse como coma flotante binaria.
- `PaymentAllocation` siempre referencia una `Sale`; su referencia a `Invoice` es opcional. No describas una imputación como ligada necesariamente a una factura.
- `Invoice` puede vincularse opcionalmente con una venta y con un `Comprobante` de `afip`; son entidades distintas con responsabilidades relacionadas, no modelos intercambiables.
- `Sale` conserva estados separados para operación, pago y situación fiscal, además de los campos de sincronización offline. Su detalle vive en `SaleItem`.
- `Product.subcategories` es una relación muchos-a-muchos; `Subcategory.category` es nullable. No reduzcas ambas asociaciones a una única jerarquía obligatoria.
- `Expense` distingue fecha de devengamiento y fecha de pago. `FinancialSnapshot` es un modelo de reportes y no hereda de `BaseModel`.
- Los campos heredados de auditoría crean referencias a usuarios en modelos concretos; se omiten del ERD para que las relaciones de negocio sigan legibles.

### Transacciones y concurrencia

La ubicación de la lógica transaccional es `services.py` o el paquete de servicios de cada aplicación, conforme a [`django-canonical`](.agents/skills/django-canonical/SKILL.md). Los límites de `transaction.atomic()` y los bloqueos deben documentarse desde el código concreto, no deducirse solo del diagrama.

Como invariante documentada del proyecto, las reducciones de stock ordenan los productos por `product_id` para mantener un orden determinístico de bloqueo en MariaDB/InnoDB. Consulta [`PROJECT_BRAIN.md`](PROJECT_BRAIN.md) y `inventory/services.py` antes de modificar ese flujo.

## Fuentes de esquema

Los modelos concretos se encuentran en `core/models.py`, `common/models.py`, `workspace/models.py`, `customers/models.py`, `sales/models.py`, `products/models.py`, `inventory/models.py`, `payments/models.py`, `bills/models.py`, `afip/models.py`, `suppliers/models.py`, `expenses/models.py` y `reports/models.py`. Las migraciones de cada app registran la evolución declarada del esquema. Si los modelos y migraciones discrepan, documenta la discrepancia y no presentes el ERD como prueba del estado productivo.

Para mantener los documentos sincronizados, sigue [`update-documentation.md`](.agents/workflows/update-documentation.md). No actualices el ERD con nombres de campos obtenidos de relaciones inversas automáticas de Django como si fueran columnas físicas.
