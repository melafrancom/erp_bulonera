# Diagrama Entidad–Relación — BULONERA ERP

> Vista a nivel de modelos Django contrastada con el código del repositorio el 16 de octubre de 2026. **No es una introspección de la base productiva**: las migraciones y el esquema desplegado pueden diferir. La arquitectura, alcance y convenciones se explican en [`DATABASE_ARCHITECTURE.md`](DATABASE_ARCHITECTURE.md); la topología vigente está en [`PROJECT_BRAIN.md`](PROJECT_BRAIN.md).

El diagrama incluye los modelos concretos de las apps del ERP, las asociaciones declaradas en esos modelos y las tablas externas de autenticación/contenido de Django que aparecen en relaciones. Los atributos son una selección de lectura, no un inventario exhaustivo de columnas. Se omiten los campos heredados de `BaseModel` (timestamps, autoría y soft-delete) para no saturar el diagrama. Los secretos y datos almacenados en ellos no se representan.

```mermaid
erDiagram
    User {
        int id PK
        string username
        string role
        boolean is_active
    }
    Group {
        int id PK
        string name
    }
    Permission {
        int id PK
        string codename
    }
    ContentType {
        int id PK
        string app_label
        string model
    }
    UserLog {
        int id PK
        string action
        text details
    }
    RegistrationRequest {
        int id PK
        string username
        string status
        string requested_role
    }
    EmailLog {
        int id PK
        string subject
        string recipient
        string status
    }
    UserPreference {
        int id PK
        boolean email_notifications
        string theme
        string font_size
    }
    Notification {
        int id PK
        string notification_type
        string level
        boolean is_read
    }
    AuditLog {
        int id PK
        string event_type
        datetime timestamp
        string object_id
    }
    Note {
        int id PK
        string title
        boolean is_pinned
    }
    Task {
        int id PK
        string title
        string priority
        boolean completed
    }
    Event {
        int id PK
        string title
        datetime start_date
        boolean all_day
    }
    CustomerSegment {
        int id PK
        string name
        decimal discount_percentage
    }
    PriceList {
        int id PK
        string name
        string list_type
        decimal percentage
    }
    Customer {
        int id PK
        string customer_type
        string cuit_cuil
        string account_modality
        decimal credit_limit
    }
    CustomerNote {
        int id PK
        string title
        boolean is_important
    }
    Quote {
        int id PK
        string number
        string status
        date valid_until
        decimal _cached_total
    }
    QuoteItem {
        int id PK
        decimal quantity
        decimal unit_price
        decimal tax_percentage
    }
    QuoteConversion {
        int id PK
        datetime converted_at
        json original_quote_data
    }
    Sale {
        int id PK
        string number
        string status
        string payment_status
        string fiscal_status
        string sync_status
    }
    SaleItem {
        int id PK
        decimal quantity
        decimal unit_price
        decimal unit_cost
    }
    Category {
        int id PK
        string name
        string slug
    }
    Subcategory {
        int id PK
        string name
        string slug
    }
    Product {
        int id PK
        string code
        string sku
        string name
        decimal price
        decimal cost
        boolean stock_control_enabled
    }
    ProductImage {
        int id PK
        string image
        boolean is_main
        int order
    }
    StockMovement {
        int id PK
        string movement_type
        int quantity
        decimal unit_cost
    }
    StockCount {
        int id PK
        date count_date
        string status
    }
    StockCountItem {
        int id PK
        int expected_quantity
        int counted_quantity
    }
    SupplierTag {
        int id PK
        string name
        string slug
    }
    Supplier {
        int id PK
        string business_name
        string trade_name
        string tax_condition
    }
    Payment {
        int id PK
        decimal amount
        string method
        string status
        date date
    }
    PaymentAllocation {
        int id PK
        decimal allocated_amount
    }
    Invoice {
        int id PK
        string number
        int tipo_comprobante
        decimal total
        string estado_fiscal
    }
    InvoiceItem {
        int id PK
        decimal cantidad
        decimal subtotal
        decimal alicuota_iva
        decimal total
    }
    WSAAToken {
        int id PK
        string cuit
        string servicio
        string ambiente
        datetime expira_en
    }
    ConfiguracionARCA {
        string empresa_cuit PK
        string ambiente
        int punto_venta
        boolean activo
    }
    Comprobante {
        int id PK
        int tipo_compr
        int punto_venta
        int numero
        string estado
    }
    ComprobRenglon {
        int id PK
        int numero_linea
        decimal subtotal
        decimal alicuota_iva
    }
    LogARCA {
        int id PK
        string tipo
        datetime timestamp
        int response_code
    }
    ExpenseCategory {
        int id PK
        string name
        string type
    }
    Expense {
        int id PK
        string description
        decimal amount_total
        date expense_date
        date payment_date
    }
    FinancialSnapshot {
        int id PK
        string type
        int period_year
        int period_month
        boolean is_stale
    }

    User }o--o{ Group : groups
    User }o--o{ Permission : user_permissions
    User ||--o{ UserLog : logs
    User o|--o{ RegistrationRequest : reviews
    User ||--o| UserPreference : preferences
    User ||--o{ Notification : receives
    User o|--o{ AuditLog : actor
    ContentType o|--o{ AuditLog : generic_target_type
    User ||--o{ Note : owns
    User ||--o{ Task : owns
    User ||--o{ Event : owns

    CustomerSegment o|--o{ Customer : segment
    PriceList o|--o{ Customer : assigned_list
    Customer ||--o{ CustomerNote : notes
    Customer o|--o{ Quote : customer
    Customer o|--o{ Sale : customer
    Customer o|--o{ Payment : customer
    Customer o|--o{ Invoice : customer
    CustomerSegment o|--o{ Quote : discount_segment
    CustomerSegment o|--o{ Sale : discount_segment

    Quote ||--o{ QuoteItem : items
    Product ||--o{ QuoteItem : quoted_product
    Quote o|--o| Sale : source_quote
    Quote ||--o| QuoteConversion : conversion
    Sale ||--o| QuoteConversion : converted_sale
    Sale ||--o{ SaleItem : items
    Product ||--o{ SaleItem : sold_product
    User o|--o{ Sale : created_by
    User o|--o{ Sale : stock_reserved_by
    User o|--o{ QuoteConversion : converted_by

    Category o|--o{ Subcategory : parent_category
    Category o|--o{ Product : category
    Product }o--o{ Subcategory : subcategories
    Supplier o|--o{ Product : main_supplier
    Product ||--o{ ProductImage : images
    Product ||--o{ StockMovement : movements
    Product ||--o{ StockCountItem : counted_product
    StockCount ||--o{ StockCountItem : items
    User o|--o{ StockCount : counted_by

    Payment ||--o{ PaymentAllocation : allocations
    Sale ||--o{ PaymentAllocation : sale
    Invoice o|--o{ PaymentAllocation : invoice
    Sale o|--o{ Invoice : source_sale
    Invoice ||--o{ InvoiceItem : items
    User o|--o{ Invoice : issued_by
    Comprobante o|--o| Invoice : fiscal_record
    ConfiguracionARCA ||--o{ Comprobante : company_config
    Sale o|--o{ Comprobante : source_sale
    Comprobante ||--o{ ComprobRenglon : lines
    Comprobante o|--o{ LogARCA : logs

    SupplierTag }o--o{ Supplier : tags
    Supplier o|--o{ Expense : supplier
    ExpenseCategory ||--o{ Expense : category
```

## Cobertura del diagrama

El diagrama incluye **40 modelos concretos propios** de `core`, `common`, `workspace`, `customers`, `sales`, `products`, `inventory`, `payments`, `bills`, `afip`, `suppliers`, `expenses` y `reports`. `TimeStampedModel`, `SoftDeleteModel` y `BaseModel` son abstractos y no representan tablas propias. `Group`, `Permission` y `ContentType` son entidades de Django incluidas solo para contextualizar relaciones.

`AuditLog.content_object` es una `GenericForeignKey`: `object_id` no constituye una FK SQL hacia cada tabla posible. Además, los campos de auditoría heredados de `BaseModel` se explican en [`DATABASE_ARCHITECTURE.md`](DATABASE_ARCHITECTURE.md), pero se excluyen de las relaciones visuales. Contrasta cualquier cambio del ERD con la declaración vigente de los modelos y migraciones.
