import 'package:file_picker/file_picker.dart';
import 'package:image_picker/image_picker.dart';
import 'package:material_ui/material_ui.dart';

import '../tema.dart';

const _tamanoMaximo = 10 * 1024 * 1024;
const _extensiones = ['pdf', 'jpg', 'jpeg', 'png', 'webp'];

/// Archivo de boleta elegido en el teléfono (foto o PDF), listo para subir.
class BoletaElegida {
  const BoletaElegida(this.bytes, this.nombre);

  final List<int> bytes;
  final String nombre;

  bool get esPdf => nombre.toLowerCase().endsWith('.pdf');

  ({List<int> bytes, String nombre}) get archivo => (bytes: bytes, nombre: nombre);
}

/// Pregunta de dónde sacar las boletas (cámara, fotos o archivos) y las lee.
/// Con la cámara se toma una foto por vez; desde fotos o archivos se pueden
/// elegir varias. Devuelve una lista vacía si el usuario cancela.
Future<List<BoletaElegida>> elegirBoletas(BuildContext context, {bool varias = true}) async {
  final origen = await showModalBottomSheet<String>(
    context: context,
    showDragHandle: true,
    backgroundColor: Colores.superficie,
    builder: (contexto) => SafeArea(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          ListTile(
            leading: const Icon(Icons.photo_camera_outlined),
            title: const Text('Sacar foto a la boleta'),
            onTap: () => Navigator.pop(contexto, 'camara'),
          ),
          ListTile(
            leading: const Icon(Icons.photo_library_outlined),
            title: Text(varias ? 'Elegir fotos' : 'Elegir una foto'),
            onTap: () => Navigator.pop(contexto, 'galeria'),
          ),
          ListTile(
            leading: const Icon(Icons.picture_as_pdf_outlined),
            title: Text(varias ? 'Elegir PDF o archivos' : 'Elegir un PDF'),
            onTap: () => Navigator.pop(contexto, 'archivo'),
          ),
        ],
      ),
    ),
  );
  if (origen == null || !context.mounted) return const [];

  final elegidas = <BoletaElegida>[];
  try {
    switch (origen) {
      case 'archivo':
        final archivos = await FilePicker.pickFiles(type: FileType.custom, allowedExtensions: _extensiones);
        for (final f in varias ? archivos : archivos.take(1)) {
          elegidas.add(BoletaElegida(await f.readAsBytes(), f.name));
        }
      case 'galeria' when varias:
        // Se reducen las fotos: una boleta se lee bien a 2.000 px y pesa mucho menos.
        for (final foto in await ImagePicker().pickMultiImage(maxWidth: 2000, maxHeight: 2000, imageQuality: 82)) {
          elegidas.add(BoletaElegida(await foto.readAsBytes(), foto.name));
        }
      default:
        final foto = await ImagePicker().pickImage(
          source: origen == 'camara' ? ImageSource.camera : ImageSource.gallery,
          maxWidth: 2000,
          maxHeight: 2000,
          imageQuality: 82,
        );
        if (foto != null) elegidas.add(BoletaElegida(await foto.readAsBytes(), foto.name));
    }
  } catch (e) {
    if (context.mounted) _avisar(context, 'No se pudo abrir: $e');
    return const [];
  }
  final grandes = elegidas.where((b) => b.bytes.length > _tamanoMaximo).toList();
  if (grandes.isNotEmpty && context.mounted) {
    _avisar(context, '${grandes.map((b) => b.nombre).join(', ')} pesa más de 10 MB.');
  }
  return elegidas.where((b) => b.bytes.length <= _tamanoMaximo).toList();
}

/// Una sola boleta (compatibilidad con el formulario manual y la tabla).
Future<BoletaElegida?> elegirBoleta(BuildContext context) async =>
    (await elegirBoletas(context, varias: false)).firstOrNull;

void _avisar(BuildContext context, String texto) =>
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(texto)));
