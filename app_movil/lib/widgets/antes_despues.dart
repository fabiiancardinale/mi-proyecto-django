import 'package:fl_chart/fl_chart.dart';
import 'package:material_ui/material_ui.dart';

import '../api/modelos.dart';
import '../formato.dart';
import '../tema.dart';
import 'tarjetas.dart';

/// Sección "Antes y después de la caldera" del resumen.
class SeccionAntesDespues extends StatefulWidget {
  const SeccionAntesDespues({super.key, required this.datos, required this.esAdmin});

  final AntesDespues datos;
  final bool esAdmin;

  @override
  State<SeccionAntesDespues> createState() => _SeccionAntesDespuesState();
}

class _SeccionAntesDespuesState extends State<SeccionAntesDespues> {
  bool _costo = false;

  @override
  Widget build(BuildContext context) {
    final d = widget.datos;
    final t = Theme.of(context).textTheme;
    final suave = t.bodyMedium?.copyWith(color: Colores.textoSuave);

    Widget contenido;
    if (d.estado == 'sin_fecha') {
      contenido = Text(
        widget.esAdmin
            ? 'Define la fecha de puesta en marcha de la caldera con «Editar» para ver la comparativa.'
            : 'Tu administrador aún no registra la fecha de puesta en marcha de la caldera.',
        style: suave,
      );
    } else if (d.estado == 'sin_pares') {
      contenido = Text(d.texto.firstOrNull ?? '', style: suave);
    } else {
      contenido = Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          for (final (clave, nombre, icono, color, dinero) in const [
            ('gas', 'Gas', Icons.local_fire_department, Colores.gas, false),
            ('costo', 'Costo', Icons.payments_outlined, Colores.costo, true),
            ('agua', 'Agua', Icons.water_drop, Colores.agua, false),
          ])
            if (d.medidas[clave] case final m?) _FilaMedida(nombre, icono, color, m, dinero),
          const SizedBox(height: 12),
          Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(color: Colores.superficie3, borderRadius: BorderRadius.circular(10)),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                for (final (i, p) in d.texto.indexed)
                  Padding(
                    padding: EdgeInsets.only(bottom: i == d.texto.length - 1 ? 0 : 6),
                    child: Text(
                      p,
                      style: i == d.texto.length - 1
                          ? t.bodySmall?.copyWith(color: Colores.textoSuave)
                          : t.bodyMedium?.copyWith(height: 1.35),
                    ),
                  ),
              ],
            ),
          ),
          const SizedBox(height: 14),
          SegmentedButton<bool>(
            segments: const [
              ButtonSegment(value: false, label: Text('Gas'), icon: Icon(Icons.local_fire_department_outlined)),
              ButtonSegment(value: true, label: Text('Costo'), icon: Icon(Icons.payments_outlined)),
            ],
            selected: {_costo},
            onSelectionChanged: (s) => setState(() => _costo = s.first),
          ),
          const SizedBox(height: 12),
          _Grafico(pares: d.pares, costo: _costo),
        ],
      );
    }

    return Seccion(
      titulo: 'Antes y después',
      icono: Icons.compare_arrows,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (d.fecha != null) ...[
            Text('Puesta en marcha de la caldera: ${fecha(d.fecha)}', style: t.bodySmall?.copyWith(color: Colores.textoSuave)),
            const SizedBox(height: 10),
          ],
          contenido,
        ],
      ),
    );
  }
}

class _FilaMedida extends StatelessWidget {
  const _FilaMedida(this.nombre, this.icono, this.color, this.m, this.dinero);

  final String nombre;
  final IconData icono;
  final Color color;
  final MedidaAD m;
  final bool dinero;

  @override
  Widget build(BuildContext context) {
    String v(double x) => dinero ? pesos(x) : '${m3(x)} m³';
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 6),
      child: Row(
        children: [
          Icon(icono, size: 18, color: color),
          const SizedBox(width: 8),
          SizedBox(width: 48, child: Text(nombre, style: const TextStyle(fontWeight: FontWeight.w600))),
          Expanded(
            child: Text.rich(
              TextSpan(children: [
                TextSpan(text: v(m.antes), style: const TextStyle(color: Colores.textoSuave)),
                const TextSpan(text: '  →  ', style: TextStyle(color: Colores.textoSuave)),
                TextSpan(text: v(m.despues), style: const TextStyle(fontWeight: FontWeight.w600)),
              ]),
              style: const TextStyle(fontSize: 13),
            ),
          ),
          Variacion(m.variacion),
        ],
      ),
    );
  }
}

class _Grafico extends StatelessWidget {
  const _Grafico({required this.pares, required this.costo});

  final List<ParAD> pares;
  final bool costo;

  @override
  Widget build(BuildContext context) {
    final color = costo ? Colores.costo : Colores.gas;
    final valores = [for (final p in pares) costo ? p.costo : p.gas];
    final maximo = valores.expand((v) => [v.$1, v.$2]).whereType<double>().fold<double>(0, (a, b) => b > a ? b : a);
    String eje(double v) {
      if (!costo) return v >= 1000 ? '${(v / 1000).toStringAsFixed(v % 1000 == 0 ? 0 : 1)}k' : v.round().toString();
      if (v >= 1e6) return '\$${(v / 1e6).toStringAsFixed(v % 1e6 == 0 ? 0 : 1)}M';
      return '\$${(v / 1e3).round()}k';
    }

    BarChartRodData barra(double? v, Color c) => BarChartRodData(
          toY: v ?? 0,
          color: v == null ? Colors.transparent : c,
          width: 8,
          borderRadius: const BorderRadius.vertical(top: Radius.circular(3)),
        );

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        SizedBox(
          height: 190,
          child: BarChart(
            BarChartData(
              maxY: maximo == 0 ? 1 : maximo * 1.15,
              alignment: BarChartAlignment.spaceAround,
              gridData: FlGridData(
                drawVerticalLine: false,
                getDrawingHorizontalLine: (_) => const FlLine(color: Colores.linea, strokeWidth: 1),
              ),
              borderData: FlBorderData(show: false),
              titlesData: FlTitlesData(
                topTitles: const AxisTitles(),
                rightTitles: const AxisTitles(),
                leftTitles: AxisTitles(
                  sideTitles: SideTitles(
                    showTitles: true,
                    reservedSize: 40,
                    getTitlesWidget: (v, meta) => SideTitleWidget(
                      meta: meta,
                      child: Text(eje(v), style: const TextStyle(fontSize: 10, color: Colores.textoSuave)),
                    ),
                  ),
                ),
                bottomTitles: AxisTitles(
                  sideTitles: SideTitles(
                    showTitles: true,
                    reservedSize: 30,
                    getTitlesWidget: (v, meta) {
                      final p = pares[v.toInt()];
                      return SideTitleWidget(
                        meta: meta,
                        child: Text(
                          '${p.mes}\n${'${p.anioAntes}'.substring(2)}→${'${p.anioDespues}'.substring(2)}',
                          textAlign: TextAlign.center,
                          style: const TextStyle(fontSize: 9.5, color: Colores.textoSuave, height: 1.1),
                        ),
                      );
                    },
                  ),
                ),
              ),
              barTouchData: BarTouchData(
                touchTooltipData: BarTouchTooltipData(
                  getTooltipColor: (_) => Colores.tinta,
                  getTooltipItem: (grupo, _, barra, i) {
                    final p = pares[grupo.x];
                    final v = i == 0 ? valores[grupo.x].$1 : valores[grupo.x].$2;
                    if (v == null) return null;
                    return BarTooltipItem(
                      '${p.mes} ${i == 0 ? p.anioAntes : p.anioDespues}\n${costo ? pesos(v) : '${m3(v)} m³'}',
                      const TextStyle(color: Colors.white, fontSize: 12, fontWeight: FontWeight.w500),
                    );
                  },
                ),
              ),
              barGroups: [
                for (final (i, v) in valores.indexed)
                  BarChartGroupData(
                    x: i,
                    barsSpace: 2,
                    barRods: [barra(v.$1, Colores.anterior.withValues(alpha: .55)), barra(v.$2, color)],
                  ),
              ],
            ),
          ),
        ),
        const SizedBox(height: 8),
        Wrap(
          spacing: 14,
          children: [
            _Leyenda(Colores.anterior, 'Antes'),
            _Leyenda(color, 'Después'),
          ],
        ),
      ],
    );
  }
}

class _Leyenda extends StatelessWidget {
  const _Leyenda(this.color, this.texto);

  final Color color;
  final String texto;

  @override
  Widget build(BuildContext context) => Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Container(width: 10, height: 10, decoration: BoxDecoration(color: color, borderRadius: BorderRadius.circular(3))),
          const SizedBox(width: 6),
          Text(texto, style: const TextStyle(fontSize: 12, color: Colores.textoSuave)),
        ],
      );
}
