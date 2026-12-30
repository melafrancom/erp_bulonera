"""Comando para verificar la vigencia de certificados X.509 activos de ARCA."""

from django.core.management.base import BaseCommand, CommandError

from afip.services.certificado_service import verificar_certificados_arca


class Command(BaseCommand):
    help = 'Verifica la vigencia de certificados ARCA activos y alerta si vencen pronto'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dias-alerta',
            type=int,
            default=30,
            help='Alertar si vence en X días',
        )

    def handle(self, *args, **options):
        resultado = verificar_certificados_arca(dias_alerta=options['dias_alerta'])

        for item in resultado['ok']:
            self.stdout.write(
                self.style.SUCCESS(f"✓ {item['cuit']}: vence el {item['fecha_str']}")
            )

        for item in resultado['por_vencer']:
            self.stdout.write(
                self.style.WARNING(
                    f"⚠️  {item['cuit']}: vence el {item['fecha_str']} "
                    f"({item['dias_restantes']} días)"
                )
            )

        for item in resultado['errores']:
            self.stderr.write(
                self.style.ERROR(f"❌ {item['cuit']}: {item['error']}")
            )

        if resultado['errores']:
            cuits = ', '.join(item['cuit'] for item in resultado['errores'])
            raise CommandError(
                f"Falló la verificación de {len(resultado['errores'])} certificado(s): {cuits}"
            )