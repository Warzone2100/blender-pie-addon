#!/usr/bin/python3
# -*- coding: utf-8 -*- #

# ##### BEGIN GPL LICENSE BLOCK #####
#
#  This program is free software; you can redistribute it and/or
#  modify it under the terms of the GNU General Public License
#  as published by the Free Software Foundation; either version 2
#  of the License, or (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with this program; if not, write to the Free Software Foundation,
#  Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301, USA.
#
# ##### END GPL LICENSE BLOCK #####

"""Convert or check models without opening Blender.

    blender --background --factory-startup --python tools/pie_batch.py -- \\
        --out converted models/

    blender --background --factory-startup --python tools/pie_batch.py -- \\
        --check models/

Reads .pie and .obj, and writes .pie. Convert writes each model under --out,
keeping the folder layout of the input. Check does the same into a temporary
folder and throws the result away, which is what a build should run.

An .obj has geometry and materials and nothing else, so a model built from
one gets defaults for everything the format cannot describe: no connectors,
no events, and the model flags left as they come. Levels follow the order of
the objects in the file.

Either way every written model is inspected and the exit status is 1 if any
file failed or any check did.

--factory-startup matters: without it a user's own add-ons and unit settings
can change the result.
"""

# Nothing in this folder may share a name with a module Blender imports at
# startup, because the folder goes on sys.path ahead of everything else.

import argparse
import json
import os
import shutil
import sys
import tempfile

import bpy


# ------------------------------------------------------------- the addon ---

def loadAddon():
    """Import the add-on, from a checkout if it is not installed.

    A checkout can sit in a folder whose name is not a usable module name,
    so fall back to loading the package straight from its path.
    """
    try:
        import pie_addon
        return pie_addon
    except ImportError:
        pass

    import importlib.util

    addonDir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    spec = importlib.util.spec_from_file_location(
        'pie_addon', os.path.join(addonDir, '__init__.py'),
        submodule_search_locations=[addonDir]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules['pie_addon'] = module
    spec.loader.exec_module(module)
    return module


# ------------------------------------------------------------ inspection ---

def readLevels(path):
    """Level sizes and header directives of a written .pie."""
    directives = []
    levels = []
    counts = None

    with open(path, 'r', encoding='utf-8', errors='replace') as fh:
        lines = fh.read().split('\n')

    ii = 0
    while ii < len(lines):
        tokens = lines[ii].split('#')[0].split()
        ii += 1

        if not tokens:
            continue

        key = tokens[0].upper()

        if key in ('TEXTURE', 'TCMASK', 'NORMALMAP', 'SPECULARMAP'):
            directives.append(key)
        elif key == 'LEVEL':
            counts = {'points': 0, 'normals': 0, 'polygons': 0}
            levels.append(counts)
        elif key in ('POINTS', 'NORMALS', 'POLYGONS') and counts is not None:
            counts[key.lower()] = int(tokens[1])
            ii += int(tokens[1])

    return directives, levels


def inspect(path):
    """Return (errors, notes) for one written model."""
    errors = []
    notes = []
    directives, levels = readLevels(path)

    if not levels:
        errors.append('no levels written')

    for ii, level in enumerate(levels, start=1):
        if not level['polygons']:
            errors.append('level %d has no polygons' % ii)
            continue

        if level['normals'] and level['normals'] != level['polygons']:
            # the game drops the whole block on a mismatch and says nothing
            errors.append(
                'level %d has %d normals for %d polygons'
                % (ii, level['normals'], level['polygons'])
            )
        elif not level['normals'] and 'NORMALMAP' in directives:
            notes.append(
                'level %d has a normal map and no normals, so the game '
                'reads the map as object space' % ii
            )

    return errors, notes


# ----------------------------------------------------------------- files ---

READABLE = ('.pie', '.obj')


def collect(paths):
    """Every readable model under the given files and folders."""
    found = []

    for path in paths:
        path = os.path.abspath(path)

        if os.path.isfile(path):
            found.append((os.path.dirname(path), path))
            continue

        for dirpath, dirnames, names in os.walk(path):
            dirnames[:] = [d for d in dirnames if d != '.git']

            for name in sorted(names):
                if name.lower().endswith(READABLE):
                    found.append((path, os.path.join(dirpath, name)))

    return sorted(set(found), key=lambda pair: pair[1])


def readObj(addon, source, args):
    """Import an .obj and give the meshes the structure a .pie needs."""
    bpy.ops.wm.obj_import(filepath=source, forward_axis=args.forward,
                          up_axis=args.up, global_scale=args.scale)

    meshObs = sorted(
        (ob for ob in bpy.context.selected_objects if ob.type == 'MESH'),
        key=addon.pie_export.naturalNameKey
    )

    if not meshObs:
        raise ValueError('no meshes in the file')

    name = os.path.splitext(os.path.basename(source))[0]
    root = addon.pie_model.makePieModel(bpy.context, name, meshObs)

    if args.normals != 'auto':
        for ob in meshObs:
            ob.pie_object_prop.exportNormals = args.normals == 'always'

    return root


def convert(addon, root, source, outDir, options, args):
    """Read one model and write it out again. Returns a result dict."""
    relative = os.path.relpath(os.path.dirname(source), root)
    destDir = os.path.normpath(os.path.join(outDir, relative))
    os.makedirs(destDir, exist_ok=True)

    result = {
        'file': source,
        'errors': [],
        'warnings': [],
        'notes': [],
        'missingTextures': [],
    }

    # a fresh scene every time, or names collide and the exporter takes
    # the output file name from the object name
    bpy.ops.wm.read_factory_settings(use_empty=True)

    try:
        if source.lower().endswith('.obj'):
            readObj(addon, source, args)
        else:
            addon.importer.pie_import(bpy.context.scene, source, options)
            result['missingTextures'] = sorted(set(addon.importer.missing))
    except (OSError, ValueError, RuntimeError) as err:
        result['errors'].append('import: %s' % err)
        return result

    roots = [ob for ob in bpy.data.objects
             if ob.pie_object_prop.pieType == 'ROOT']

    if not roots:
        result['errors'].append('no root object was created')
        return result

    try:
        addon.exporter.pie_export(bpy.context.scene, destDir + os.sep, roots)
    except (OSError, ValueError, RuntimeError) as err:
        result['errors'].append('export: %s' % err)
        return result

    result['warnings'] = list(addon.exporter.warnings)

    written = os.path.join(
        destDir, os.path.splitext(os.path.basename(source))[0] + '.pie'
    )
    result['output'] = written

    if not os.path.isfile(written):
        result['errors'].append('nothing was written to %s' % written)
        return result

    errors, notes = inspect(written)
    result['errors'] += errors
    result['notes'] += notes

    if not args.quiet:
        print('%s -> %s%s' % (source, written,
                              '  FAILED' if result['errors'] else ''))

    return result


# ------------------------------------------------------------------ main ---

def parseArgs(argv):
    parser = argparse.ArgumentParser(
        prog='pie_batch',
        description='Convert or check .pie models without opening Blender'
    )
    parser.add_argument('paths', nargs='+',
                        help='.pie or .obj files, or folders to read')
    parser.add_argument('--out', default=None,
                        help='where to write, required unless --check')
    parser.add_argument('--check', action='store_true',
                        help='write to a temporary folder and discard it')
    parser.add_argument('--materials', action='store_true',
                        help='build materials, which needs the textures')
    parser.add_argument('--texdir', default='',
                        help='where to look for texture pages')
    parser.add_argument('--json', default=None,
                        help='write the full report to this file')
    parser.add_argument('-q', '--quiet', action='store_true',
                        help='only print the summary')
    parser.add_argument('--normals', default='auto',
                        choices=('auto', 'always', 'never'),
                        help='write normals for a model read from .obj. '
                             'auto follows whether the file had any')
    parser.add_argument('--scale', type=float, default=1.0,
                        help='scale applied while reading .obj')
    parser.add_argument('--forward', default='NEGATIVE_Z',
                        help='forward axis of the .obj files')
    parser.add_argument('--up', default='Y',
                        help='up axis of the .obj files')
    return parser.parse_args(argv)


def main():
    argv = sys.argv[1:]

    if '--' in sys.argv:
        argv = sys.argv[sys.argv.index('--') + 1:]

    args = parseArgs(argv)

    if not args.check and not args.out:
        print('pass --out, or --check to run without writing anything',
              file=sys.stderr)
        return 2

    addon = loadAddon()
    addon.register()
    addon.exporter.verbose = not args.quiet

    options = addon.pie_import.ImportOptions(
        createMaterials=args.materials, texDir=args.texdir
    )

    outDir = args.out
    temporary = None

    if args.check:
        temporary = tempfile.mkdtemp(prefix='pie_batch_')
        outDir = temporary

    files = collect(args.paths)
    results = []

    try:
        for root, source in files:
            results.append(
                convert(addon, root, source, outDir, options, args)
            )
    finally:
        if temporary:
            shutil.rmtree(temporary, ignore_errors=True)

    failed = [r for r in results if r['errors']]
    warned = [r for r in results if r['warnings']]
    noted = [r for r in results if r['notes']]
    missing = sorted({name for r in results for name in r['missingTextures']})

    print('-' * 70)
    print('%d model(s), %d failed, %d with warnings, %d noted'
          % (len(results), len(failed), len(warned), len(noted)))

    for result in failed:
        print('  FAILED  %s' % result['file'])
        for message in result['errors']:
            print('            %s' % message)

    for result in warned:
        for message in result['warnings']:
            print('  WARNING %s' % message)

    if missing:
        print('  %d texture(s) not found, first few: %s'
              % (len(missing), ', '.join(missing[:5])))

    if args.json:
        with open(args.json, 'w') as fh:
            json.dump({'results': results, 'failed': len(failed)}, fh,
                      indent=2, sort_keys=True)
        print('  report written to %s' % args.json)

    sys.stdout.flush()
    return 1 if failed else 0


if __name__ == '__main__':
    # bpy does not always return from a normal interpreter exit
    os._exit(main())
