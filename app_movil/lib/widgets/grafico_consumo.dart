import 'dart:math' as math;

import 'package:fl_chart/fl_chart.dart';
import 'package:material_ui/material_ui.dart';

import '../api/modelos.dart';
import '../formato.dart';
import '../tema.dart';

enum Magnitud { agua, gas, costo }

/// Barras mensuales de un año comparadas con otro, para agua, gas o costo.
class GraficoConsumo extends StatelessWidget {
  const GraficoConsumo({
    super.key,
    required this.magnitud,
    required this.anio,
    required this.serie,
    this.anioComparado,
    this.serieComparada,
    this.puestaEnMarcha,
  });

  final Magnitud magnitud;
  final int anio;
  final Serie serie;
  final int? anioComparado;
  final Serie? serieComparada;

  /// Fecha de puesta en marcha: se marca con una línea si su año se muestra.
  final DateTime? puestaEnMarcha;

  static const _altoEtiqueta = 18.0;
  static const _altoEjeX = 22.0; // reservedSize por defecto de los títulos de abajo

  bool get _marcaEnPrincipal => puestaEnMarcha?.year == anio;
  bool get _marcaVisible => _marcaEnPrincipal || (anioComparado != null && puestaEnMarcha?.year == anioComparado);

  /// Pone el gráfico bajo una línea punteada en la fecha de puesta en marcha.
  /// fl_chart no dibuja líneas verticales en gráficos de barras, así que se
  /// calcula la posición: 12 grupos repartidos en el ancho útil del gráfico.
  Widget _conMarca(Widget grafico, {required double ejeY}) {
    if (!_marcaVisible) return grafico;
    final f = puestaEnMarcha!;
    final diasMes = DateTime(f.year, f.month + 1, 0).day;
    final color = _marcaEnPrincipal ? Colores.primario : Colores.anterior;
    final texto = _marcaEnPrincipal ? 'Puesta en marcha' : 'Puesta en marcha ${f.year}';
    return LayoutBuilder(builder: (context, c) {
      final ancho = c.maxWidth - ejeY;
      final x = ejeY + ancho / 12 * (f.month - 1 + (f.day - 1) / diasMes);
      const anchoTexto = 120.0;
      return Stack(
        children: [
          Positioned(
            left: x - 0.75,
            top: _altoEtiqueta,
            bottom: _altoEjeX,
            child: CustomPaint(size: const Size(1.5, double.infinity), painter: _Punteada(color)),
          ),
          Positioned(
            left: (x - anchoTexto / 2).clamp(0, c.maxWidth - anchoTexto),
            top: 0,
            width: anchoTexto,
            child: Text(texto,
                textAlign: TextAlign.center,
                style: TextStyle(fontSize: 10.5, fontWeight: FontWeight.w600, color: color)),
          ),
          Positioned.fill(top: _altoEtiqueta, child: grafico),
        ],
      );
    });
  }

  List<double?> _valores(Serie s) => switch (magnitud) {
        Magnitud.agua => s.agua,
        Magnitud.gas => s.gas,
        Magnitud.costo => s.costo,
      };

  /// Etiqueta del eje: m³ tal cual; pesos abreviados ($15M, $800k).
  String _eje(double v) {
    if (magnitud != Magnitud.costo) return v.round().toString();
    if (v >= 1e6) return '\$${(v / 1e6).toStringAsFixed(v % 1e6 == 0 ? 0 : 1)}M';
    if (v >= 1e3) return '\$${(v / 1e3).round()}k';
    return '\$${v.round()}';
  }

  @override
  Widget build(BuildContext context) {
    final color = switch (magnitud) {
      Magnitud.agua => Colores.agua,
      Magnitud.gas => Colores.gas,
      Magnitud.costo => Colores.costo,
    };
    final principal = _valores(serie);
    final comparada = serieComparada == null ? null : _valores(serieComparada!);

    final maximo = [...principal, ...?comparada].whereType<double>().fold<double>(0, (a, b) => b > a ? b : a);
    final paso = _pasoRedondo(maximo / 4);
    final tope = paso * 4 < maximo * 1.05 ? paso * 5 : paso * 4;

    BarChartRodData barra(double? v, Color c) => BarChartRodData(
          toY: v ?? 0,
          color: v == null ? Colors.transparent : c,
          width: comparada == null ? 12 : 6,
          borderRadius: const BorderRadius.vertical(top: Radius.circular(3)),
        );

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        SizedBox(
          height: 200 + (_marcaVisible ? _altoEtiqueta : 0),
          child: _conMarca(ejeY: magnitud == Magnitud.costo ? 42 : 36, BarChart(
            BarChartData(
              maxY: tope,
              alignment: BarChartAlignment.spaceAround,
              gridData: FlGridData(
                drawVerticalLine: false,
                horizontalInterval: paso,
                getDrawingHorizontalLine: (_) => const FlLine(color: Colores.linea, strokeWidth: 1),
              ),
              borderData: FlBorderData(show: false),
              titlesData: FlTitlesData(
                topTitles: const AxisTitles(),
                rightTitles: const AxisTitles(),
                leftTitles: AxisTitles(
                  sideTitles: SideTitles(
                    showTitles: true,
                    reservedSize: magnitud == Magnitud.costo ? 42 : 36,
                    interval: paso,
                    getTitlesWidget: (valor, meta) => SideTitleWidget(
                      meta: meta,
                      child: Text(_eje(valor), style: const TextStyle(fontSize: 10, color: Colores.textoSuave)),
                    ),
                  ),
                ),
                bottomTitles: AxisTitles(
                  sideTitles: SideTitles(
                    showTitles: true,
                    getTitlesWidget: (valor, meta) => SideTitleWidget(
                      meta: meta,
                      child: Text(mesesCortos[valor.toInt()][0],
                          style: const TextStyle(fontSize: 10, color: Colores.textoSuave)),
                    ),
                  ),
                ),
              ),
              barTouchData: BarTouchData(
                touchTooltipData: BarTouchTooltipData(
                  getTooltipColor: (_) => Colores.tinta,
                  getTooltipItem: (grupo, _, barra, indiceBarra) {
                    final valores = indiceBarra == 0 ? principal : comparada!;
                    final v = valores[grupo.x];
                    if (v == null) return null;
                    final a = indiceBarra == 0 ? anio : anioComparado;
                    return BarTooltipItem(
                      '${mesesCortos[grupo.x]} $a\n${magnitud == Magnitud.costo ? pesos(v) : '${m3(v)} m³'}',
                      const TextStyle(color: Colors.white, fontSize: 12, fontWeight: FontWeight.w500),
                    );
                  },
                ),
              ),
              barGroups: [
                for (var i = 0; i < 12; i++)
                  BarChartGroupData(
                    x: i,
                    barsSpace: 2,
                    barRods: [
                      barra(principal[i], color),
                      if (comparada != null) barra(comparada[i], Colores.anterior.withValues(alpha: .55)),
                    ],
                  ),
              ],
            ),
          )),
        ),
        const SizedBox(height: 10),
        Wrap(
          spacing: 14,
          children: [
            _Leyenda(color: color, texto: '$anio'),
            if (comparada != null) _Leyenda(color: Colores.anterior, texto: '$anioComparado'),
          ],
        ),
      ],
    );
  }
}

/// Redondea el paso del eje a 1, 2, 2,5 o 5 por potencia de 10 (10, 20, 25, 50...).
double _pasoRedondo(double bruto) {
  if (bruto <= 0) return 2.5;
  final magnitud = math.pow(10, (math.log(bruto) / math.ln10).floor()).toDouble();
  for (final m in const [1.0, 2.0, 2.5, 5.0, 10.0]) {
    if (bruto <= m * magnitud) return m * magnitud;
  }
  return 10 * magnitud;
}

class _Leyenda extends StatelessWidget {
  const _Leyenda({required this.color, required this.texto});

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

class _Punteada extends CustomPainter {
  const _Punteada(this.color);

  final Color color;

  @override
  void paint(Canvas canvas, Size size) {
    final pincel = Paint()
      ..color = color
      ..strokeWidth = size.width;
    for (double y = 0; y < size.height; y += 7) {
      canvas.drawLine(Offset(size.width / 2, y), Offset(size.width / 2, (y + 4).clamp(0, size.height)), pincel);
    }
  }

  @override
  bool shouldRepaint(_Punteada old) => old.color != color;
}
