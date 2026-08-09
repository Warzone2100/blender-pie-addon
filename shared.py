# Polygon line flags. The game reads the field as hexadecimal and tests
# these two bits: one says texture coordinates follow on the line, the other
# that four texture animation values come before them.
PIE_POLY_TEX = 0x200
PIE_POLY_TEXANIM = 0x4000
PIE_POLY_KNOWN = PIE_POLY_TEX | PIE_POLY_TEXANIM


# TYPE bit saying the model is team coloured. A version 2 or 3 model sets
# it instead of naming a TCMASK, and the game works the name out.
PIE_TYPE_TCMASK = 0x10000


import bpy
import re


e_PieVersion = (
    ('2', 'PIE 2', 'Legacy format.'),
    ('3', 'PIE 3', 'Stable format.'),
    ('4', 'PIE 4', 'Latest format. Allows model flags and textures to be defined for each level.')
)

e_ObjectPieType = (
    ('NONE', 'None', 'None'),
    ('ROOT', 'Root', 'PIE root object'),
    ('LEVEL', 'Level', (
        'PIE level. These must always be a mesh '
        'and parented to a "Root" PIE object'
        )),
    ('SHADOW', 'Shadow (WZ2100 4.0+)', (
        'PIE level shadow. These must always be a '
        'mesh and parented to a "Level" PIE object'
        )),
    ('CONNECTOR', 'Connector', (
        'PIE level connector. These must always '
        'be parented to a "Level" PIE object'
        )),
)

e_ObjectPieShadowType = (
    ('DEFAULT', 'Default', 'The shadow will default to the level mesh'),
    ('CUSTOM', 'Custom', (
        'Define the level shadow with a PIE "Shadow" mesh object. '
        'This object must be parented to the level object'
        )),
    # ('CONVEXHULL', 'Convex Hull', (
    #     'Define the level shadow with a convex hull of the level mesh'
    #     )),
)

e_ShadingModel = (
    ('PRINCIPLED', 'Principled', (
        'Wire the texture maps into a Principled BSDF. Lit by the Blender '
        'scene, so it is indicative rather than a match for the game'
        )),
    ('WZ', 'Warzone 2100', (
        'Reproduce the game\'s own lighting, using its default sun and light '
        'levels. Ignores the lights in the Blender scene'
        )),
)

e_TexMapSlot = (
    ('TEXTURE', 'Base', 'Determines the basic color for the model. This texture should always be defined for textured models'),
    ('TCMASK', 'Team', 'Determines the team color mask for the model'),
    ('NORMALMAP', 'Norm', 'Determines the normal map for the model'),
    ('SPECULARMAP', 'Spec', 'Determines the specular map for the model'),
)

e_TexMapTileset = (
    ('0', 'Arizona', 'The default tileset. For any defined texture map, there should always be one defined for this tileset'),
    ('1', 'Urban', 'This texture will be used on game maps which use the Urban tileset'),
    ('2', 'Rockies', 'This texture will be used on game maps which use the Rockies tileset'),
)


def naturalNameKey(ob):
    """Sort key for object names which compares digit runs by value.

    Blender lists children in plain alphabetical order, which would place
    "Level10" before "Level2" and permute the exported level indices.
    """
    return [int(part) if part.isdigit() else part.lower()
            for part in re.split(r'(\d+)', ob.name)]


def getLevelObjects(root):
    """The model's level meshes, in the order the file holds them."""
    found = []

    for child in sorted(root.children, key=naturalNameKey):
        if (child.pie_object_prop.pieType == 'LEVEL'
                and child.type == 'MESH'):
            found.append(child)
            found.extend(getLevelObjects(child))

    return found


def getActionCurves(animData):
    """The curves of the slot this animated object is bound to.

    From Blender 4.4 one action can animate several objects, each bound to
    its own slot, and the flat list on the action only reaches the first
    of them. Earlier versions have no slots and the flat list is all there
    is.
    """
    action = animData.action

    if action is None:
        return []

    slot = getattr(animData, 'action_slot', None)

    if slot is None:
        return action.fcurves

    for layer in action.layers:
        for strip in layer.strips:
            channels = strip.channelbag(slot)

            if channels is not None:
                return channels.fcurves

    return action.fcurves


def bindActionSlot(animData, name):
    """Bind the object to a slot in its action and name it after the model.

    From Blender 4.4 an action keeps its curves in a slot, and the first
    one is only made when the first curve is added. An action assigned
    before that happens leaves the object bound to nothing, and an object
    bound to nothing is not animated at all.
    """
    action = animData.action

    if action is None or not hasattr(animData, 'action_slot'):
        return

    slots = getattr(action, 'slots', None)

    if not slots:
        return

    if animData.action_slot is None:
        animData.action_slot = slots[0]

    slot = animData.action_slot

    # identifier is the display name with a two letter kind in front of it
    # and is not writable, name_display is the part which is
    if slot is not None and hasattr(slot, 'name_display'):
        slot.name_display = name


def actionIsShared(action, owner):
    """True when something other than this object is bound to the action.

    Removing an action takes every slot in it, so a shared one has to be
    left where it is.
    """
    if getattr(action, 'slots', None) is not None and len(action.slots) > 1:
        return True

    for ob in bpy.data.objects:
        if ob is owner:
            continue

        animData = ob.animation_data

        if animData is not None and animData.action is action:
            return True

    return False


def findPieRootObject(ob):
    ob_field = ob.pie_object_prop

    # check if object is already a PIE ROOT
    if ob_field.pieType == 'ROOT':
        return ob

    # if object has no parent, there is no PIE ROOT
    if ob.parent == None:
        return None

    ob_parents_remain = True
    child_ob = ob
    while ob_parents_remain:
        # getting parent of last checked object
        parent_ob = child_ob.parent
        parent_field = parent_ob.pie_object_prop

        # if parent object itself has no more parents, this is the last iteration
        if parent_ob.parent == None:
            ob_parents_remain = False

        # if parent object is the PIE ROOT, return it
        if parent_field.pieType == 'ROOT':
            return parent_ob
        else:
            # this parent was not a PIE ROOT, use this object as the child in the next iteration
            child_ob = parent_ob

    # if not PIE ROOT is found at this point, there is not a PIE ROOT for this object
    return None


def getTexAnimGrp(bm):
    layer = bm.faces.layers.int.get('pieTexAnimGrp')

    # if a face layer with that name exists, return it
    if layer:
        return layer

    # if not, create one with that name
    layer = bm.faces.layers.int.new('pieTexAnimGrp')

    # initialize values such that it can't match a potential list item index
    for face in bm.faces:
        face[layer] = -1

    return layer


def getPieUnusedTexMapSlot(ob):
    tilesetCount = len(e_TexMapTileset)
    slotTypes = list(list(zip(*e_TexMapSlot))[0])
    slots = [slotTypes.copy() for ii in range(tilesetCount)]

    tilesetIndex = 0

    for txm in ob.pie_tex_maps:
        try:  # remove slot from tileset to mark it as unavailable
            slots[int(txm.tileset)].remove(txm.slot)
        except ValueError:
            pass  # existing tex maps have a duplicate of slot

    # if all slots in this tileset are used, remove the tileset and move the tileset counter to the next
    for ii in range(tilesetCount):
        if not len(slots[0]):
            slots.pop(0)
            tilesetIndex += 1
        else:
            break

    if len(slots):
        return slotTypes.index(slots[0][0]), tilesetIndex
    else:
        return None  # no unused slots
