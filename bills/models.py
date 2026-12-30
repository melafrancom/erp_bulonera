# bills/models.py

import uuid
from django.db import models
from django.conf import settings
from django.core.validators import MinValueValidator, MaxValueValidator
from decimal import Decimal
from django.utils import timezone

from common.models import BaseModel
from common.utils import format_quantity


class Invoice(BaseModel):
    """
    Factura emitida — documento fiscal vinculado a una Venta y (opcionalmente)
    a un Comprobante ARCA autorizado.

    Estados fiscales:
      - borrador:   Creada pero no enviada a ARCA
      - pendiente:  Enviada a ARCA, esperando respuesta
      - autorizada: CAE obtenido
      - rechazada:  ARCA rechazó
      - anulada:    Nota de crédito emitida posteriormente
    """

    ESTADO_FISCAL_CHOICES = [
        ('borrador', 'Borrador'),
        ('pendiente', 'Pendiente'),
        ('autorizada', 'Autorizada'),
        ('rechazada', 'Rechazada'),
        ('anulada', 'Anulada'),
    ]

    TIPO_COMPROBANTE_CHOICES = [
        (1, 'Factura A'),
        (2, 'Nota de Débito A'),
        (3, 'Nota de Crédito A'),
        (6, 'Factura B'),
        (7, 'Nota de Débito B'),
        (8, 'Nota de Crédito B'),
        (81, 'Tique Factura A'),
        (82, 'Tique Factura B'),
        (83, 'Tique a Consumidor Final'),
        (85, 'Nota de Crédito Tique A'),
        (86, 'Nota de Crédito Tique B'),
        (87, 'Nota de Crédito Tique C'),
    ]

    # ── Relaciones ────────────────────────────────────────────────
    uuid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    sale = models.ForeignKey(
        'sales.Sale',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='facturas',
        help_text='Venta origen de esta factura'
    )
    comprobante_arca = models.OneToOneField(
        'afip.Comprobante',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='factura',
        help_text='Comprobante ARCA asociado (trámite fiscal)'
    )
    customer = models.ForeignKey(
        'customers.Customer',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='facturas'
    )
    emitida_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='facturas_emitidas'
    )

    # ── Identificación fiscal ─────────────────────────────────────
    number = models.CharField(
        max_length=50,
        blank=True,
        default='',
        db_index=True,
        help_text='Número completo: PPPP-NNNNNNNN (vacío en borradores)'
    )
    tipo_comprobante = models.IntegerField(
        choices=TIPO_COMPROBANTE_CHOICES,
        default=6,
        help_text='Tipo de comprobante AFIP (1=Factura A, 6=Factura B, etc.)'
    )
    punto_venta = models.IntegerField(
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(9999)]
    )
    numero_secuencial = models.IntegerField(
        null=True,
        blank=True,
        default=None,
        validators=[MinValueValidator(1)],
        help_text='Número secuencial definitivo dentro del punto de venta (NULL en borradores/rechazadas)'
    )

    # ── Datos del cliente (snapshot al emitir) ────────────────────
    cliente_cuit = models.CharField(
        max_length=13,
        blank=True,
        default='',
        help_text='CUIT del cliente al momento de emitir'
    )
    cliente_razon_social = models.CharField(max_length=255, default='-')
    cliente_condicion_iva = models.CharField(
        max_length=10,
        blank=True,
        default='',
        help_text='Condición IVA del cliente al emitir (RI, MONO, CF, EX, NR)'
    )
    cliente_domicilio = models.CharField(max_length=255, blank=True, default='')

    # ── Montos ────────────────────────────────────────────────────
    subtotal = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00'))],
        help_text='Suma de (precio × cantidad) de todos los items'
    )
    descuento_total = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('0.00'),
        help_text='Suma total de descuentos'
    )
    neto_gravado = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00'))],
        help_text='Base imponible (subtotal - descuentos)'
    )
    monto_iva = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('0.00'),
        help_text='Suma de IVA'
    )
    monto_no_gravado = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('0.00'),
        help_text='Montos no gravados'
    )
    monto_exento = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('0.00'),
        help_text='Montos exentos de IVA'
    )
    total = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.01'))]
    )

    # ── ARCA / CAE ────────────────────────────────────────────────
    cae = models.CharField(max_length=14, blank=True)
    cae_vencimiento = models.DateField(null=True, blank=True)
    estado_fiscal = models.CharField(
        max_length=20,
        choices=ESTADO_FISCAL_CHOICES,
        default='borrador',
        db_index=True
    )
    observaciones_afip = models.TextField(
        blank=True,
        default='',
        help_text='Errores u observaciones retornados por ARCA/AFIP'
    )

    # ── Fechas ────────────────────────────────────────────────────
    fecha_emision = models.DateField(
        default=timezone.now,
        help_text='Fecha del comprobante (puede diferir de created_at)'
    )
    fecha_vto_pago = models.DateField(
        null=True,
        blank=True,
        help_text='Fecha de vencimiento del pago'
    )

    # ── Notas y Motivo ────────────────────────────────────────────
    motivo = models.CharField(
        max_length=255,
        blank=True,
        default='',
        help_text='Motivo o concepto de la Nota de Crédito / Descuento comercial o Factura'
    )
    observaciones = models.TextField(blank=True)

    class Meta:
        verbose_name = 'Factura'
        verbose_name_plural = 'Facturas'
        ordering = ['-fecha_emision', '-number']
        indexes = [
            models.Index(fields=['estado_fiscal']),
            models.Index(fields=['fecha_emision']),
            models.Index(fields=['cliente_cuit']),
            models.Index(fields=['tipo_comprobante', 'punto_venta', 'numero_secuencial']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['tipo_comprobante', 'punto_venta', 'numero_secuencial'],
                name='unique_invoice_number'
            ),
        ]

    def __str__(self):
        tipo_display = dict(self.TIPO_COMPROBANTE_CHOICES).get(self.tipo_comprobante, '?')
        ident = self.number or f"Borrador #{self.pk or 'nuevo'}"
        return f"{tipo_display} {ident}"

    @property
    def numero_completo(self):
        if self.numero_secuencial is None:
            return 'BORRADOR'
        return f"{self.punto_venta:04d}-{self.numero_secuencial:08d}"

    @property
    def letra(self):
        """Letra fiscal del comprobante según AFIP ('A', 'B', 'C')."""
        return {
            1: 'A', 2: 'A', 3: 'A',
            6: 'B', 7: 'B', 8: 'B',
            11: 'C', 12: 'C', 13: 'C',
        }.get(self.tipo_comprobante, '?')

    @property
    def discrimina_iva(self):
        """
        Indica si el comprobante discrimina IVA conforme a la ley tributaria argentina.
        Factura A discrimina IVA (emisor RI a receptor RI).
        Factura B y C no discriminan IVA (precios con IVA incluido al consumidor final).
        """
        return self.letra == 'A'

    @property
    def total_paid(self):
        """
        Total cobrado contra esta factura.
        Calcula la suma de alocaciones confirmadas activas vinculadas a esta factura.
        """
        from payments.models import PaymentAllocation
        result = PaymentAllocation.objects.filter(
            invoice=self,
            payment__status='confirmed',
            is_active=True
        ).aggregate(total=models.Sum('allocated_amount'))
        return result['total'] or Decimal('0.00')

    @property
    def balance_due(self):
        """
        Saldo pendiente de cobro de esta factura.
        Diferencia entre total de factura y pagos confirmados.
        """
        # Usar valor absoluto porque el total puede ser negativo (NC)
        return abs(self.total) - self.total_paid

    @property
    def payment_status(self):
        """
        Estado de cobro derivado de las alocaciones activas.
        
        Valores:
          - 'paid':              Factura cobrada totalmente
          - 'partially_paid':    Factura parcialmente cobrada
          - 'unpaid':            Factura sin cobros registrados
        """
        paid = self.total_paid
        total = abs(self.total)
        
        if paid >= total:
            return 'paid'
        elif paid > 0:
            return 'partially_paid'
        return 'unpaid'


class InvoiceItem(BaseModel):
    """
    Renglón de factura — snapshot de un SaleItem al momento de facturar.
    """
    invoice = models.ForeignKey(
        Invoice,
        on_delete=models.CASCADE,
        related_name='items'
    )

    # Snapshot del producto
    producto_nombre = models.CharField(max_length=255)
    producto_codigo = models.CharField(max_length=50, blank=True)

    # Montos
    cantidad = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        validators=[MinValueValidator(Decimal('0.0001'))]
    )
    precio_unitario = models.DecimalField(
        max_digits=16,
        decimal_places=6,
        validators=[MinValueValidator(Decimal('0.00'))]
    )
    descuento = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('0.00')
    )
    subtotal = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        help_text='precio × cantidad - descuento'
    )

    # IVA
    alicuota_iva = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('21.00'),
        help_text='Porcentaje IVA (0, 10.5, 21, 27)'
    )
    monto_iva = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('0.00')
    )
    total = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    # Orden
    numero_linea = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ['numero_linea']
        verbose_name = 'Renglón de Factura'
        verbose_name_plural = 'Renglones de Factura'

    def __str__(self):
        return f"Línea {self.numero_linea}: {self.producto_nombre}"

    @property
    def cantidad_display(self):
        return format_quantity(self.cantidad)

    @property
    def precio_unitario_con_iva(self):
        """Precio unitario con IVA incluido (para Factura B / C)."""
        ali = (self.alicuota_iva or Decimal('21.00')) / Decimal('100')
        return (self.precio_unitario * (Decimal('1') + ali)).quantize(Decimal('0.01'))

    @property
    def subtotal_con_iva(self):
        """Subtotal neto con IVA incluido (total de línea)."""
        return self.total or (self.subtotal + (self.monto_iva or Decimal('0.00')))
