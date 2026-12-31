import shutil
import time
from datetime import datetime
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Lock

import frida

from domain import LESSON_BOOST_MAX, PARAM_MAX, POINT_MAX, RESOURCE_MAX, SUBJECT_MAX, TEACHER_SUBJECT_MAX
from game_paths import game_saves, validate_backup_root


GAME_NAME = "KairoGames.exe"
DEFAULT_BACKUP_ROOT = Path(__file__).resolve().parent / "backups"

IL2CPP_SCRIPT = r"""
const game = Process.getModuleByName('GameAssembly.dll');
const POINTER = Process.pointerSize;
const PARAM_MAX = __PARAM_MAX__;
const SUBJECT_MAX = __SUBJECT_MAX__;
const TEACHER_SUBJECT_MAX = __TEACHER_SUBJECT_MAX__;
const RESOURCE_MAX = __RESOURCE_MAX__;
const POINT_MAX = __POINT_MAX__;
const LESSON_BOOST_MAX = __LESSON_BOOST_MAX__;
function fn(name, ret, args) {
  return new NativeFunction(game.getExportByName(name), ret, args, 'mscdecl');
}
const api = {
  domainGet: fn('il2cpp_domain_get', 'pointer', []),
  domainAssemblies: fn('il2cpp_domain_get_assemblies', 'pointer', ['pointer', 'pointer']),
  assemblyImage: fn('il2cpp_assembly_get_image', 'pointer', ['pointer']),
  classFromName: fn('il2cpp_class_from_name', 'pointer', ['pointer', 'pointer', 'pointer']),
  classFields: fn('il2cpp_class_get_fields', 'pointer', ['pointer', 'pointer']),
  classParent: fn('il2cpp_class_get_parent', 'pointer', ['pointer']),
  className: fn('il2cpp_class_get_name', 'pointer', ['pointer']),
  classNamespace: fn('il2cpp_class_get_namespace', 'pointer', ['pointer']),
  fieldName: fn('il2cpp_field_get_name', 'pointer', ['pointer']),
  fieldOffset: fn('il2cpp_field_get_offset', 'uint', ['pointer']),
  fieldStaticGet: fn('il2cpp_field_static_get_value', 'void', ['pointer', 'pointer']),
  objectClass: fn('il2cpp_object_get_class', 'pointer', ['pointer']),
  arrayLength: fn('il2cpp_array_length', 'uint', ['pointer']),
  threadAttach: fn('il2cpp_thread_attach', 'pointer', ['pointer']),
  classMethod: fn('il2cpp_class_get_method_from_name', 'pointer', ['pointer', 'pointer', 'int']),
  runtimeInvoke: fn('il2cpp_runtime_invoke', 'pointer', ['pointer', 'pointer', 'pointer', 'pointer']),
  objectNew: fn('il2cpp_object_new', 'pointer', ['pointer']),
  arrayNew: fn('il2cpp_array_new', 'pointer', ['pointer', 'uint32']),
  classElementClass: fn('il2cpp_class_get_element_class', 'pointer', ['pointer'])
};
const domain = api.domainGet();
api.threadAttach(domain);
function text(pointer) {
  return pointer.isNull() ? null : pointer.readUtf8String();
}
function findClass(namespace, name) {
  const size = Memory.alloc(POINTER);
  const assemblies = api.domainAssemblies(domain, size);
  const namespacePointer = Memory.allocUtf8String(namespace);
  const namePointer = Memory.allocUtf8String(name);
  for (let i = 0; i < size.readU32(); i++) {
    const image = api.assemblyImage(assemblies.add(i * POINTER).readPointer());
    const klass = api.classFromName(image, namespacePointer, namePointer);
    if (!klass.isNull()) return klass;
  }
  throw new Error('找不到类：' + namespace + '.' + name);
}
const appClass = findClass('ui', 'AppData');
const saveClass = findClass('savedata', 'SaveData');
const systemDataClass = findClass('savedata', 'SystemData');
const humanClass = findClass('game', 'Human');
const characterClass = findClass('data', 'Character');
const clubClass = findClass('data', 'ClubData');
const itemClass = findClass('data', 'ItemData');
const skillClass = findClass('data', 'SkillData');
const jobClass = findClass('data', 'JobData');
const storeClass = findClass('game', 'Store');
const chipModelClass = findClass('data', 'ChipModel');
const trophyDataClass = findClass('data', 'TrophyData');
const researchDataClass = findClass('data', 'ResearchData');
const scriptDataClass = findClass('kairo.framework.script', 'ScriptData');
const scriptCodeClass = findClass('kairo.framework.script', 'ScriptCode');
const formulaDataClass = findClass('kairo.framework.formula', 'FormulaData');
const delayScriptClass = findClass('kairo.framework.script', 'DelayScript');
const scriptEngineClass = findClass('kairo.framework.script', 'ScriptEngine');
const formManagerClass = findClass('kairo.framework.form', 'FormManager');
const subFormClass = findClass('form', 'SubForm');
const int32Class = findClass('System', 'Int32');
const fieldCache = new Map();
const methodCache = new Map();
function qualifiedName(klass) {
  const namespace = text(api.classNamespace(klass));
  const name = text(api.className(klass));
  return namespace ? namespace + '.' + name : name;
}
function getField(klass, name) {
  const original = klass;
  const key = original.toString() + ':' + name;
  if (fieldCache.has(key)) return fieldCache.get(key);
  while (!klass.isNull()) {
    const iterator = Memory.alloc(POINTER);
    iterator.writePointer(NULL);
    for (;;) {
      const field = api.classFields(klass, iterator);
      if (field.isNull()) break;
      if (text(api.fieldName(field)) === name) {
        fieldCache.set(key, field);
        return field;
      }
    }
    klass = api.classParent(klass);
  }
  throw new Error('找不到字段：' + qualifiedName(original) + '.' + name);
}
function offset(klass, name) {
  return api.fieldOffset(getField(klass, name));
}
function getMethod(klass, name, count) {
  const original = klass;
  const key = original.toString() + ':' + name + ':' + count;
  if (methodCache.has(key)) return methodCache.get(key);
  while (!klass.isNull()) {
    const method = api.classMethod(klass, Memory.allocUtf8String(name), count);
    if (!method.isNull()) {
      methodCache.set(key, method);
      return method;
    }
    klass = api.classParent(klass);
  }
  throw new Error('找不到方法：' + qualifiedName(original) + '.' + name + '/' + count);
}
function staticObject(klass, name) {
  const output = Memory.alloc(POINTER);
  output.writePointer(NULL);
  api.fieldStaticGet(getField(klass, name), output);
  return output.readPointer();
}
function staticInt(klass, name) {
  const output = Memory.alloc(4);
  api.fieldStaticGet(getField(klass, name), output);
  return output.readS32();
}
function teacherMaxLevel(character) {
  const thresholds = staticObject(characterClass, 'LEVEL_MAX');
  if (thresholds.isNull()) throw new Error('老师等级表尚未初始化');
  const growth = character.add(offset(characterClass, 'grow_')).readS32();
  if (growth < 0 || growth >= api.arrayLength(thresholds)) throw new Error('老师成长类型异常：' + growth);
  return thresholds.add(16 + growth * 4).readS32();
}
function invokeObject0(klass, object, name) {
  const exception = Memory.alloc(POINTER);
  exception.writePointer(NULL);
  const result = api.runtimeInvoke(getMethod(klass, name, 0), object, NULL, exception);
  if (!exception.readPointer().isNull()) throw new Error(name + ' 调用失败');
  return result;
}
function invokeInt0(klass, object, name) {
  const exception = Memory.alloc(POINTER);
  exception.writePointer(NULL);
  const result = api.runtimeInvoke(getMethod(klass, name, 0), object, NULL, exception);
  if (!exception.readPointer().isNull() || result.isNull()) throw new Error(name + ' 调用失败');
  return result.add(8).readS32();
}
function invokeVoid1(klass, object, name, first) {
  const a = Memory.alloc(4);
  a.writeS32(first);
  const args = Memory.alloc(POINTER);
  args.writePointer(a);
  const exception = Memory.alloc(POINTER);
  exception.writePointer(NULL);
  api.runtimeInvoke(getMethod(klass, name, 1), object, args, exception);
  if (!exception.readPointer().isNull()) throw new Error(name + ' 调用失败');
}
function invokeVoid2(klass, object, name, first, second) {
  const a = Memory.alloc(4);
  const b = Memory.alloc(4);
  a.writeS32(first);
  b.writeS32(second);
  const args = Memory.alloc(POINTER * 2);
  args.writePointer(a);
  args.add(POINTER).writePointer(b);
  const exception = Memory.alloc(POINTER);
  exception.writePointer(NULL);
  api.runtimeInvoke(getMethod(klass, name, 2), object, args, exception);
  if (!exception.readPointer().isNull()) throw new Error(name + ' 调用失败');
}
function app() {
  const current = staticObject(appClass, 'instance_');
  if (current.isNull()) throw new Error('游戏尚未初始化');
  return current;
}
function save() {
  const current = invokeObject0(appClass, app(), 'get_save_');
  if (current.isNull()) throw new Error('尚未载入存档');
  return current;
}
function world() {
  const current = app().add(offset(appClass, 'world_')).readPointer();
  if (current.isNull()) throw new Error('游戏世界尚未初始化，请进入存档');
  return current;
}
function managedString(pointer) {
  if (pointer.isNull()) return '';
  return pointer.add(12).readUtf16String(pointer.add(8).readS32());
}
function collection(object) {
  if (object.isNull()) return [];
  const klass = api.objectClass(object);
  if (qualifiedName(klass).includes('[]')) {
    const result = [];
    for (let i = 0; i < api.arrayLength(object); i++) result.push(object.add(16 + i * POINTER).readPointer());
    return result;
  }
  let itemsField = NULL;
  let sizeField = NULL;
  let listField = NULL;
  let currentClass = klass;
  while (!currentClass.isNull()) {
    const iterator = Memory.alloc(POINTER);
    iterator.writePointer(NULL);
    for (;;) {
      const field = api.classFields(currentClass, iterator);
      if (field.isNull()) break;
      const name = text(api.fieldName(field));
      if (name === '_items') itemsField = field;
      if (name === '_size') sizeField = field;
      if (name === 'list_') listField = field;
    }
    currentClass = api.classParent(currentClass);
  }
  if (!listField.isNull()) return collection(object.add(api.fieldOffset(listField)).readPointer());
  if (itemsField.isNull() || sizeField.isNull()) throw new Error('不支持的集合：' + qualifiedName(klass));
  const items = object.add(api.fieldOffset(itemsField)).readPointer();
  const count = object.add(api.fieldOffset(sizeField)).readS32();
  if (count < 0 || count > 10000) throw new Error('集合数量异常：' + count);
  const result = [];
  for (let i = 0; i < count; i++) result.push(items.add(16 + i * POINTER).readPointer());
  return result;
}
function humans() {
  const result = [];
  const seen = new Set();
  const objects = collection(world().add(offset(api.objectClass(world()), 'objects_')).readPointer());
  for (const human of objects) {
    if (human.isNull() || qualifiedName(api.objectClass(human)) !== 'game.Human') continue;
    const id = human.add(offset(humanClass, 'charaId_')).readS32();
    if (seen.has(id)) continue;
    seen.add(id);
    result.push(human);
  }
  return result;
}
function intArray(object, name, minimum) {
  const array = object.add(offset(api.objectClass(object), name)).readPointer();
  if (array.isNull() || api.arrayLength(array) < minimum) throw new Error(name + ' 数组异常');
  const result = [];
  for (let i = 0; i < minimum; i++) result.push(array.add(16 + i * 4).readS32());
  return result;
}
function clubName(id) {
  if (id < 0) return '未担任';
  const clubs = staticObject(clubClass, 'data_');
  if (clubs.isNull()) throw new Error('社团列表尚未初始化');
  for (let i = 0; i < api.arrayLength(clubs); i++) {
    const club = clubs.add(16 + i * POINTER).readPointer();
    if (!club.isNull() && club.add(offset(clubClass, '_id_')).readS32() === id) {
      return managedString(club.add(offset(clubClass, '_name_')).readPointer());
    }
  }
  throw new Error('老师顾问社团异常：' + id);
}
function dreamJob(human) {
  const dream = human.add(offset(humanClass, 'dream_')).readS32();
  if (dream < 0) return null;
  const jobs = collection(staticObject(jobClass, 'data_'));
  return jobs.find(job => job.add(offset(jobClass, '_id_')).readS32() === dream) || null;
}
function jobRequirements(job) {
  const paramsPointer = job.add(offset(jobClass, 'param_')).readPointer();
  if (paramsPointer.isNull() || api.arrayLength(paramsPointer) < 6) throw new Error('志愿属性门槛异常');
  const params = [];
  for (let i = 0; i < 6; i++) params.push(paramsPointer.add(16 + i * 4).readS32());
  return {
    category: job.add(offset(jobClass, 'category_')).readS32(),
    attitude: job.add(offset(jobClass, 'attitude_')).readS32(),
    params,
    subject: job.add(offset(jobClass, 'subject_')).readS32()
  };
}
function dreamScore(job, human) {
  const args = Memory.alloc(POINTER);
  args.writePointer(human);
  const exception = Memory.alloc(POINTER);
  exception.writePointer(NULL);
  const result = api.runtimeInvoke(getMethod(jobClass, 'GetDreamScore', 1), job, args, exception);
  if (!exception.readPointer().isNull() || result.isNull()) throw new Error('志愿合格率读取失败');
  return result.add(8).readS32();
}
function readHuman(human) {
  const character = invokeObject0(humanClass, human, 'GetCharacter');
  if (character.isNull()) throw new Error('人物数据为空');
  const kind = human.add(offset(humanClass, 'type_')).readS32();
  const result = {
    id: human.add(offset(humanClass, 'charaId_')).readS32(),
    kind,
    name: managedString(invokeObject0(humanClass, human, 'GetName')),
    category: character.add(offset(characterClass, 'category_')).readS32(),
    level: character.add(offset(characterClass, 'level_')).readS32(),
    params: intArray(character, 'param_', 6),
    subjects: intArray(character, 'subject_', 5)
  };
  if (kind === 0) {
    result.attitude = human.add(offset(humanClass, 'attitude_')).readS32();
    result.attitudeRank = invokeInt0(humanClass, human, 'GetAttitude');
    const job = dreamJob(human);
    result.dream = human.add(offset(humanClass, 'dream_')).readS32();
    result.dreamName = job ? managedString(job.add(offset(jobClass, '_name_')).readPointer()) : '未设置';
    result.dreamScore = job ? dreamScore(job, human) : null;
    result.dreamMatched = false;
    if (job) {
      const required = jobRequirements(job);
      result.dreamMatched = (required.category < 0 || required.category === result.category) &&
        required.attitude === result.attitudeRank &&
        required.params.every((value, index) => result.params[index] >= value) &&
        result.subjects.reduce((sum, value) => sum + value, 0) >= required.subject;
    }
    const sRoom = human.add(offset(humanClass, 'room_')).readPointer();
    const sGrade = human.add(offset(humanClass, 'grade_')).readS32();
    const sClass = human.add(offset(humanClass, 'class_')).readS32();
    result.className = !sRoom.isNull() && sGrade >= 0 && sClass >= 0
      ? (sGrade + 1) + '年' + (sClass + 1) + '班'
      : '未分班';
  }
  if (kind === 1) {
    result.maxLevel = teacherMaxLevel(character);
    result.learnedSkills = intArray(character, 'getSkill_', 7).filter(id => id >= 0);
    result.activeSkill = character.add(offset(characterClass, 'skill_')).readS32();
    const room = human.add(offset(humanClass, 'room_')).readPointer();
    const grade = human.add(offset(humanClass, 'grade_')).readS32();
    const classNumber = human.add(offset(humanClass, 'class_')).readS32();
    result.homeroom = !room.isNull() && grade >= 0 && classNumber >= 0
      ? (grade + 1) + '年' + (classNumber + 1) + '班'
      : '未担任';
    result.advisor = clubName(human.add(offset(humanClass, 'club_')).readS32());
  }
  return result;
}
function findHuman(id, kind) {
  if (!Number.isInteger(id)) throw new Error('人物 ID 无效');
  for (const human of humans()) {
    if (human.add(offset(humanClass, 'charaId_')).readS32() === id &&
        human.add(offset(humanClass, 'type_')).readS32() === kind) return human;
  }
  throw new Error('人物已离开当前名单，请刷新后重试');
}
function saveIndices() {
  return {
    money: staticInt(saveClass, 'SAVEL_MONEY'),
    literary: staticInt(saveClass, 'SAVEI_LITERARY_POINT'),
    science: staticInt(saveClass, 'SAVEI_SCIENCE_POINT'),
    culture: staticInt(saveClass, 'SAVEL_CULTURE_POINT')
  };
}
function resourceAddress(key) {
  const currentSave = save();
  const indices = saveIndices();
  if (key === 'money') {
    const values = invokeObject0(saveClass, currentSave, 'get_lngs');
    if (values.isNull() || api.arrayLength(values) <= indices.money) throw new Error('金钱数组异常');
    return values.add(16 + indices.money * 32);
  }
  if (!['literary', 'science', 'culture'].includes(key)) throw new Error('未知资源：' + key);
  const values = invokeObject0(saveClass, currentSave, 'get_ints');
  if (values.isNull() || api.arrayLength(values) <= indices[key]) throw new Error('点数数组异常');
  return values.add(16 + indices[key] * 16);
}
function readResource(key) {
  const address = resourceAddress(key);
  return key === 'money' ? address.add(8).readS64().toNumber() : address.add(4).readS32();
}
function readResources() {
  return {
    money: readResource('money'),
    culture: readResource('culture'),
    literary: readResource('literary'),
    science: readResource('science')
  };
}
function writeResource(key, value) {
  const address = resourceAddress(key);
  if (key === 'money') {
    const bitmask = address.readU64();
    address.add(8).writeS64(new Int64(value));
    address.add(16).writeU64(bitmask.xor(new UInt64(value)));
  } else {
    const bitmask = address.readS32();
    address.add(4).writeS32(value);
    address.add(8).writeS32((bitmask ^ value) | 0);
  }
  if (readResource(key) !== value) throw new Error(key + ' 写入后校验失败');
}
function highSpeedAddress() {
  const currentSave = invokeObject0(appClass, app(), 'get_sysSave_');
  if (currentSave.isNull()) throw new Error('系统设置尚未初始化');
  const values = invokeObject0(systemDataClass, currentSave, 'get_ints');
  const index = staticInt(systemDataClass, 'SYSSAVEI_OPEN_HIGHSPEED');
  if (values.isNull() || api.arrayLength(values) <= index) throw new Error('高速模式字段异常');
  return values.add(16 + index * 16);
}
function readHighSpeed() {
  return highSpeedAddress().add(4).readS32() !== 0;
}
function applyHighSpeed(unlocked) {
  if (typeof unlocked !== 'boolean') throw new Error('高速模式状态无效');
  const address = highSpeedAddress();
  const value = unlocked ? 1 : 0;
  const bitmask = address.readS32();
  address.add(4).writeS32(value);
  address.add(8).writeS32((bitmask ^ value) | 0);
  if (readHighSpeed() !== unlocked) throw new Error('高速模式写入后校验失败');
  return unlocked;
}
let lessonBoost = 0;
Interceptor.attach(getMethod(humanClass, 'GetClassUpSubject', 2).readPointer(), {
  onLeave(retval) {
    if (lessonBoost > 0) retval.replace(lessonBoost);
  }
});
function readLessonBoost() {
  return lessonBoost;
}
function applyLessonBoost(value) {
  if (!Number.isInteger(value) || value < 1 || value > LESSON_BOOST_MAX) {
    throw new Error('特别授课固定提升必须在 1 到 ' + LESSON_BOOST_MAX + ' 之间');
  }
  lessonBoost = value;
  return lessonBoost;
}
function restoreLessonBoost() {
  lessonBoost = 0;
  return lessonBoost;
}
function checkInteger(value, label, maximum) {
  if (!Number.isInteger(value) || value < 0 || value > maximum) {
    throw new Error(label + ' 必须在 0 到 ' + maximum + ' 之间');
  }
}
function applyResources(changes) {
  const keys = Object.keys(changes);
  if (!keys.length) return readResources();
  for (const key of keys) {
    if (!['money', 'literary', 'science', 'culture'].includes(key)) throw new Error('未知资源：' + key);
    checkInteger(changes[key], key, key === 'money' ? RESOURCE_MAX : POINT_MAX);
    resourceAddress(key);
  }
  for (const key of keys) writeResource(key, changes[key]);
  return readResources();
}
function applyHuman(changes) {
  const kind = changes.kind;
  if (kind !== 0 && kind !== 1) throw new Error('人物类型无效');
  const human = findHuman(changes.id, kind);
  const current = readHuman(human);
  const character = invokeObject0(humanClass, human, 'GetCharacter');
  if (kind === 0) {
    checkInteger(changes.category, '学生类型', 7);
    if (!Number.isInteger(changes.attitude) || changes.attitude < 0 || changes.attitude > 4) throw new Error('学生状态无效');
    if (!Array.isArray(changes.params) || changes.params.length !== 6) throw new Error('学生属性必须为六项');
    for (const value of changes.params) checkInteger(value, '学生属性', PARAM_MAX);
  } else {
    const maximum = teacherMaxLevel(character);
    if (!Number.isInteger(changes.level) || changes.level < 1 || changes.level > maximum) {
      throw new Error('授课等级必须在 1 到 ' + maximum + ' 之间');
    }
  }
  if (!Array.isArray(changes.subjects) || changes.subjects.length !== 5) throw new Error('学科数值必须为五项');
  for (const value of changes.subjects) checkInteger(value, '学科数值', kind === 0 ? SUBJECT_MAX : TEACHER_SUBJECT_MAX);
  if (kind === 0) {
    character.add(offset(characterClass, 'category_')).writeS32(changes.category);
    if (current.attitudeRank !== changes.attitude) human.add(offset(humanClass, 'attitude_')).writeS32(changes.attitude * 100);
    for (let i = 0; i < 6; i++) {
      if (current.params[i] !== changes.params[i]) invokeVoid2(humanClass, human, 'SetParam', i, changes.params[i]);
    }
  } else if (current.level !== changes.level) {
    invokeVoid1(characterClass, character, 'SetTeacherLevel', changes.level);
  }
  for (let i = 0; i < 5; i++) {
    if (current.subjects[i] !== changes.subjects[i]) invokeVoid2(humanClass, human, 'SetSubject', i, changes.subjects[i]);
  }
  return readHuman(human);
}
function applyStudentsFit(changes) {
  if (!Array.isArray(changes.ids) || !changes.ids.length) throw new Error('请先勾选学生');
  const wanted = new Set(changes.ids);
  if (wanted.size !== changes.ids.length) throw new Error('学生 ID 重复');
  const plans = [];
  for (const id of wanted) {
    if (!Number.isInteger(id)) throw new Error('学生 ID 无效');
    const human = findHuman(id, 0);
    const character = invokeObject0(humanClass, human, 'GetCharacter');
    const job = dreamJob(human);
    if (!job) continue;
    const required = jobRequirements(job);
    if (required.category < -1 || required.category > 7) throw new Error('志愿性格要求异常：' + required.category);
    if (required.attitude < 0 || required.attitude > 4) throw new Error('志愿态度要求异常：' + required.attitude);
    if (required.subject < 0 || required.subject > 500) throw new Error('志愿学科要求异常：' + required.subject);
    const current = readHuman(human);
    const params = required.params.map((value, index) => {
      checkInteger(value, '志愿属性门槛', PARAM_MAX);
      return Math.max(current.params[index], value);
    });
    const subjects = current.subjects.slice();
    let deficit = Math.max(0, required.subject - subjects.reduce((sum, value) => sum + value, 0));
    while (deficit > 0) {
      let target = -1;
      for (let i = 0; i < subjects.length; i++) {
        if (subjects[i] < SUBJECT_MAX && (target < 0 || subjects[i] < subjects[target])) target = i;
      }
      if (target < 0) throw new Error('学科成绩无法满足志愿要求');
      subjects[target]++;
      deficit--;
    }
    plans.push({human, character, current, required, params, subjects});
  }
  const students = [];
  for (const plan of plans) {
    const {human, character, current, required, params, subjects} = plan;
    if (required.category >= 0 && current.category !== required.category) character.add(offset(characterClass, 'category_')).writeS32(required.category);
    for (let i = 0; i < 6; i++) {
      if (current.params[i] !== params[i]) invokeVoid2(humanClass, human, 'SetParam', i, params[i]);
    }
    for (let i = 0; i < 5; i++) {
      if (current.subjects[i] !== subjects[i]) invokeVoid2(humanClass, human, 'SetSubject', i, subjects[i]);
    }
    if (current.attitudeRank !== required.attitude) {
      human.add(offset(humanClass, 'attitude_')).writeS32(required.attitude * 100);
    }
    const result = readHuman(human);
    if (!result.dreamMatched) throw new Error('学生 ' + result.id + ' 志愿适配后校验失败');
    students.push(result);
  }
  return {students};
}
function itemMaximum() {
  let store = staticObject(storeClass, 'instance_');
  if (store.isNull()) store = invokeObject0(storeClass, NULL, 'GetInstance');
  if (store.isNull()) throw new Error('库存管理器尚未初始化');
  const maximum = invokeInt0(storeClass, store, 'GetMax');
  if (maximum <= 0 || maximum > 100000) throw new Error('库存上限异常：' + maximum);
  return maximum;
}
function itemObjects() {
  const array = staticObject(itemClass, 'data_');
  if (array.isNull()) throw new Error('道具列表尚未初始化');
  const result = [];
  for (let i = 0; i < api.arrayLength(array); i++) {
    const item = array.add(16 + i * POINTER).readPointer();
    if (item.isNull()) continue;
    const id = item.add(offset(itemClass, '_id_')).readS32();
    if (id >= 2 && id < 200) result.push(item);
  }
  return result;
}
function readItem(item) {
  return {
    id: item.add(offset(itemClass, '_id_')).readS32(),
    name: managedString(invokeObject0(itemClass, item, 'GetName')),
    count: item.add(offset(itemClass, 'stock_')).readS32()
  };
}
function readItems() {
  return {maximum: itemMaximum(), items: itemObjects().map(readItem)};
}
function applyItems(changes) {
  if (!Array.isArray(changes.ids) || !changes.ids.length) throw new Error('请先勾选道具');
  const wanted = new Set(changes.ids);
  for (const id of wanted) if (!Number.isInteger(id)) throw new Error('道具 ID 无效');
  const maximum = itemMaximum();
  const safeMax = changes.safeMax === true;
  const target = safeMax ? Math.max(0, maximum - 1) : changes.value;
  checkInteger(target, '道具数量', maximum);
  const plans = [];
  for (const item of itemObjects()) {
    const id = item.add(offset(itemClass, '_id_')).readS32();
    if (!wanted.has(id)) continue;
    plans.push({item, id, current: item.add(offset(itemClass, 'stock_')).readS32()});
  }
  if (plans.length !== wanted.size) throw new Error('道具列表已变化，请刷新后重试');
  for (const plan of plans) {
    if (plan.current === target) continue;
    const stateAddress = plan.item.add(offset(itemClass, 'state_'));
    if (target > 0 && stateAddress.readS32() === 0) {
      plan.item.add(offset(itemClass, '_new_')).writeU8(1);
      stateAddress.writeS32(1);
    }
    plan.item.add(offset(itemClass, 'stock_')).writeS32(target);
    if (target === 0) stateAddress.writeS32(0);
  }
  for (const plan of plans) {
    if (plan.item.add(offset(itemClass, 'stock_')).readS32() !== target) {
      throw new Error(plan.id + ' 号道具写入后校验失败');
    }
  }
  return readItems();
}
function skillObjects() {
  const array = staticObject(skillClass, 'data_');
  if (array.isNull()) throw new Error('技能列表尚未初始化');
  const result = [];
  for (let i = 0; i < api.arrayLength(array); i++) {
    const skill = array.add(16 + i * POINTER).readPointer();
    if (!skill.isNull()) result.push(skill);
  }
  return result;
}
function readSkill(skill) {
  return {
    id: skill.add(offset(skillClass, '_id_')).readS32(),
    name: managedString(skill.add(offset(skillClass, '_name_')).readPointer())
  };
}
function applyTeacherSkill(changes) {
  if (!Number.isInteger(changes.id) || !Number.isInteger(changes.skillId)) throw new Error('老师或技能 ID 无效');
  const human = findHuman(changes.id, 1);
  const skills = skillObjects();
  const target = skills.find(skill => skill.add(offset(skillClass, '_id_')).readS32() === changes.skillId);
  if (!target) throw new Error('技能 ID 无效');
  const character = invokeObject0(humanClass, human, 'GetCharacter');
  const previousId = character.add(offset(characterClass, 'skill_')).readS32();
  if (previousId === changes.skillId) return readHuman(human);
  const previous = previousId >= 0
    ? skills.find(skill => skill.add(offset(skillClass, '_id_')).readS32() === previousId)
    : null;
  if (previousId >= 0 && !previous) throw new Error('老师当前技能异常：' + previousId);
  const targetUse = target.add(offset(skillClass, 'use_')).readS32();
  const previousUse = previous ? previous.add(offset(skillClass, 'use_')).readS32() : 0;
  if (previous) invokeObject0(humanClass, human, 'UnsetSkill');
  invokeVoid1(humanClass, human, 'SetSkill', changes.skillId);
  if (character.add(offset(characterClass, 'skill_')).readS32() !== changes.skillId) {
    throw new Error('技能写入后校验失败');
  }
  if (target.add(offset(skillClass, 'use_')).readS32() !== targetUse + 1) {
    throw new Error('新技能使用计数校验失败');
  }
  if (previous && previous.add(offset(skillClass, 'use_')).readS32() !== previousUse - 1) {
    throw new Error('旧技能使用计数校验失败');
  }
  return readHuman(human);
}

function chipDataArray() {
  const array = staticObject(chipModelClass, 'data_');
  if (array.isNull()) throw new Error('建筑模型列表尚未初始化');
  return array;
}
function listLayout(listObj) {
  const k = api.objectClass(listObj);
  return {
    items: offset(k, '_items'),
    size: offset(k, '_size'),
    ver: offset(k, '_version')
  };
}
function scriptQueueInfo() {
  let queued = -1;
  let topIsGameForm = false;
  let topLabel = '未知';
  try {
    const seInst = staticObject(scriptEngineClass, 'instance_');
    if (!seInst.isNull()) {
      const dl = seInst.add(offset(scriptEngineClass, 'delayScripts_')).readPointer();
      if (!dl.isNull()) queued = dl.add(listLayout(dl).size).readS32();
    }
  } catch (_e) {}
  try {
    const fm = invokeObject0(formManagerClass, NULL, 'GetInstance');
    if (!fm.isNull()) {
      const top = invokeObject0(api.objectClass(fm), fm, 'GetTopForm');
      if (!top.isNull()) {
        topLabel = text(api.className(api.objectClass(top)));
        topIsGameForm = topLabel === 'GameForm';
        if (topLabel === 'SubForm') {
          const tp = top.add(offset(subFormClass, 'type_')).readPointer();
          const known = ['TYPE_NEW_BUILD', 'TYPE_MAIN_MENU', 'TYPE_DIALOG', 'TYPE_EVENT', 'TYPE_PRESENT'];
          for (const nm of known) {
            const tid = staticObject(subFormClass, nm);
            if (!tid.isNull() && tp.equals(tid)) {
              topLabel = 'SubForm(' + nm + ')';
              break;
            }
          }
        }
      } else {
        topLabel = '无';
      }
    }
  } catch (e) {
    topLabel = '读取失败: ' + String(e);
  }
  return {queued, topIsGameForm, topLabel};
}
function readMisc() {
  const buildings = [];
  const cmArray = chipDataArray();
  const cmLen = api.arrayLength(cmArray);
  const cId = offset(chipModelClass, '_id_');
  const cName = offset(chipModelClass, '_name_');
  const cState = offset(chipModelClass, 'state_');
  const cNew = offset(chipModelClass, '_new_');
  const cAcq = offset(chipModelClass, 'acquired_');
  const cCat = offset(chipModelClass, 'buildCategory_');
  const cType = offset(chipModelClass, 'type_');
  for (let i = 0; i < cmLen; i++) {
    const o = cmArray.add(16 + i * POINTER).readPointer();
    if (o.isNull()) continue;
    buildings.push({
      id: o.add(cId).readS32(),
      name: managedString(o.add(cName).readPointer()),
      state: o.add(cState).readS32(),
      isNew: o.add(cNew).readU8(),
      acquired: o.add(cAcq).readU8(),
      cat: o.add(cCat).readS32(),
      type: o.add(cType).readS32()
    });
  }
  const trophies = [];
  const tdArray = staticObject(trophyDataClass, 'data_');
  if (!tdArray.isNull()) {
    const tLen = api.arrayLength(tdArray);
    const tId = offset(trophyDataClass, '_id_');
    const tSort = offset(trophyDataClass, '_sort_');
    const tName = offset(trophyDataClass, '_name_');
    const tExp = offset(trophyDataClass, 'explainText_');
    const tComp = offset(trophyDataClass, 'completeText_');
    const tDone = offset(trophyDataClass, 'isComplete_');
    const tCur = offset(trophyDataClass, 'current_');
    const tGoal = offset(trophyDataClass, 'goal_');
    for (let i = 0; i < tLen; i++) {
      const o = tdArray.add(16 + i * POINTER).readPointer();
      if (o.isNull()) continue;
      trophies.push({
        id: o.add(tId).readS32(),
        sort: o.add(tSort).readS32(),
        name: managedString(o.add(tName).readPointer()),
        explain: managedString(o.add(tExp).readPointer()),
        completeText: managedString(o.add(tComp).readPointer()),
        complete: o.add(tDone).readU8() !== 0,
        current: o.add(tCur).readS32(),
        goal: o.add(tGoal).readS32()
      });
    }
  }
  const researchStates = [];
  const rdArray = staticObject(researchDataClass, 'data_');
  if (!rdArray.isNull()) {
    const rLen = api.arrayLength(rdArray);
    const rState = offset(researchDataClass, 'state_');
    for (let i = 0; i < rLen; i++) {
      const o = rdArray.add(16 + i * POINTER).readPointer();
      researchStates.push(o.isNull() ? -1 : o.add(rState).readS32());
    }
  }
  return {buildings, trophies, researchStates, queue: scriptQueueInfo()};
}
function validateIdList(ids, maximum) {
  if (!Array.isArray(ids) || !ids.length) throw new Error('请先选择要操作的建筑');
  if (ids.length > maximum) throw new Error('单次最多操作 ' + maximum + ' 项建筑，请分批操作');
  const seen = new Set();
  for (const id of ids) {
    if (!Number.isInteger(id)) throw new Error('建筑 ID 无效');
    seen.add(id);
  }
  return Array.from(seen);
}
function applyBuildingState(changes) {
  if (!changes || typeof changes.unlocked !== 'boolean') throw new Error('目标获取状态无效');
  const wanted = new Set(validateIdList(changes.ids, 200));
  const cmArray = chipDataArray();
  const cmLen = api.arrayLength(cmArray);
  const idOff = offset(chipModelClass, '_id_');
  const stOff = offset(chipModelClass, 'state_');
  const newOff = offset(chipModelClass, '_new_');
  const targets = [];
  const found = new Set();
  for (let i = 0; i < cmLen; i++) {
    const o = cmArray.add(16 + i * POINTER).readPointer();
    if (o.isNull()) continue;
    const id = o.add(idOff).readS32();
    if (wanted.has(id) && !found.has(id)) {
      found.add(id);
      targets.push(o);
    }
  }
  if (found.size !== wanted.size) throw new Error('部分建筑 ID 未在游戏列表中找到，本次未写入');
  const targetState = changes.unlocked ? 1 : 0;
  for (const o of targets) {
    o.add(stOff).writeS32(targetState);
    o.add(newOff).writeU8(changes.unlocked ? 1 : 0);
  }
  for (const o of targets) {
    if (o.add(stOff).readS32() !== targetState) throw new Error('建筑获取状态写入后回读校验失败');
  }
  return readMisc();
}
let nativeBuildTemplate = null;
function initNativeBuildTemplate() {
  const rdArray = staticObject(researchDataClass, 'data_');
  if (rdArray.isNull()) throw new Error('研究数据列表尚未初始化');
  const rExecs = offset(researchDataClass, 'execsScript_');
  const rItem = offset(researchDataClass, 'item_');
  const sdCodes = offset(scriptDataClass, 'Codes');
  const scFormula = offset(scriptCodeClass, 'formula_');
  const fdContents = offset(formulaDataClass, 'Contents');
  const n = api.arrayLength(rdArray);
  for (let i = 0; i < n; i++) {
    const ro = rdArray.add(16 + i * POINTER).readPointer();
    if (ro.isNull()) continue;
    const sd = ro.add(rExecs).readPointer();
    if (sd.isNull()) continue;
    const codes = sd.add(sdCodes).readPointer();
    if (codes.isNull() || api.arrayLength(codes) < 1) continue;
    const sc0 = codes.add(16).readPointer();
    if (sc0.isNull()) continue;
    const fd = sc0.add(scFormula).readPointer();
    const contents = fd.add(fdContents).readPointer();
    if (contents.isNull() || api.arrayLength(contents) < 1) continue;
    const c0 = contents.add(16).readPointer();
    const ck = api.objectClass(c0);
    const vOff = offset(ck, 'Value');
    if (c0.add(vOff).readS32() !== 5) continue;
    const alist = c0.add(offset(ck, 'Arguments')).readPointer();
    if (alist.isNull()) continue;
    const lo = listLayout(alist);
    const items = alist.add(lo.items).readPointer();
    const argFd = items.add(16).readPointer();
    const argC = argFd.add(fdContents).readPointer();
    const litNode = argC.add(16).readPointer();
    if (litNode.add(offset(api.objectClass(litNode), 'Value')).readS32() !== ro.add(rItem).readS32()) continue;
    nativeBuildTemplate = sc0;
    return;
  }
  throw new Error('未找到原生建築脚本模板');
}
function buildChipScriptData(chipId) {
  if (nativeBuildTemplate === null) initNativeBuildTemplate();
  const scFormula = offset(scriptCodeClass, 'formula_');
  const fdContents = offset(formulaDataClass, 'Contents');
  function cloneFd(fd) {
    if (fd.isNull()) return NULL;
    const out = api.objectNew(formulaDataClass);
    const sc = fd.add(fdContents).readPointer();
    if (!sc.isNull()) {
      const n = api.arrayLength(sc);
      const ec = api.classElementClass(api.objectClass(sc));
      const na = api.arrayNew(ec, n);
      for (let i = 0; i < n; i++) na.add(16 + i * POINTER).writePointer(cloneNode(sc.add(16 + i * POINTER).readPointer()));
      out.add(fdContents).writePointer(na);
    }
    return out;
  }
  function cloneNode(node) {
    if (node.isNull()) return NULL;
    const nk = api.objectClass(node);
    const out = api.objectNew(nk);
    const typeO = offset(nk, 'Type');
    const valO = offset(nk, 'Value');
    out.add(typeO).writeS32(node.add(typeO).readS32());
    out.add(valO).writeS32(node.add(valO).readS32());
    const ao = offset(nk, 'Arguments');
    const sl = node.add(ao).readPointer();
    if (sl.isNull()) {
      out.add(ao).writePointer(NULL);
    } else {
      const lk = api.objectClass(sl);
      const lo = listLayout(sl);
      const si = sl.add(lo.items).readPointer();
      const size = sl.add(lo.size).readS32();
      const nl = api.objectNew(lk);
      const ec = api.classElementClass(api.objectClass(si));
      const ni = api.arrayNew(ec, api.arrayLength(si));
      for (let i = 0; i < size; i++) ni.add(16 + i * POINTER).writePointer(cloneFd(si.add(16 + i * POINTER).readPointer()));
      nl.add(lo.items).writePointer(ni);
      nl.add(lo.size).writeS32(size);
      nl.add(lo.ver).writeS32(0);
      out.add(ao).writePointer(nl);
    }
    return out;
  }
  const clonedCode = api.objectNew(scriptCodeClass);
  clonedCode.add(offset(scriptCodeClass, 'type_')).writeS32(nativeBuildTemplate.add(offset(scriptCodeClass, 'type_')).readS32());
  clonedCode.add(offset(scriptCodeClass, 'rank_')).writeS32(nativeBuildTemplate.add(offset(scriptCodeClass, 'rank_')).readS32());
  const cFd = cloneFd(nativeBuildTemplate.add(scFormula).readPointer());
  clonedCode.add(scFormula).writePointer(cFd);
  const sd = api.objectNew(scriptDataClass);
  const ca = api.arrayNew(scriptCodeClass, 1);
  ca.add(16).writePointer(clonedCode);
  sd.add(offset(scriptDataClass, 'Codes')).writePointer(ca);

  const cc0 = cFd.add(fdContents).readPointer().add(16).readPointer();
  const alist = cc0.add(offset(api.objectClass(cc0), 'Arguments')).readPointer();
  const lo = listLayout(alist);
  const aitem0 = alist.add(lo.items).readPointer().add(16).readPointer();
  const ac0 = aitem0.add(fdContents).readPointer().add(16).readPointer();
  ac0.add(offset(api.objectClass(ac0), 'Value')).writeS32(chipId);
  return sd;
}
function unlockBuildingsNative(changes) {
  const wanted = validateIdList(changes && changes.ids, 30);
  const stateBefore = readMisc();
  const byId = new Map();
  for (const b of stateBefore.buildings) byId.set(b.id, b);
  for (const id of wanted) {
    if (!byId.has(id)) throw new Error('建筑 ID ' + id + ' 不存在，未入队');
  }
  const targets = wanted.filter(id => byId.get(id).state === 0);
  const skipped = wanted.length - targets.length;
  const ctorMethod = getMethod(delayScriptClass, '.ctor', 4);
  const dsWait = offset(delayScriptClass, 'wait_');
  const seInst = staticObject(scriptEngineClass, 'instance_');
  if (seInst.isNull()) throw new Error('脚本引擎尚未初始化');
  const dl = seInst.add(offset(scriptEngineClass, 'delayScripts_')).readPointer();
  const addMethod = getMethod(api.objectClass(dl), 'Add', 1);

  const prepared = [];
  for (const id of targets) {
    const sd = buildChipScriptData(id);
    const mToStr = getMethod(scriptDataClass, 'ToString', 0);
    const ex0 = Memory.alloc(POINTER);
    ex0.writePointer(NULL);
    const ts = api.runtimeInvoke(mToStr, sd, NULL, ex0);
    const scriptText = ex0.readPointer().isNull() ? managedString(ts) : '';
    if (scriptText.indexOf('(' + id + ')') < 0) throw new Error('原生脚本校验失败：' + scriptText);

    const ds = api.objectNew(delayScriptClass);
    const argiArr = api.arrayNew(int32Class, 16);
    const cArgs = Memory.alloc(POINTER * 4);
    cArgs.add(0).writePointer(sd);
    cArgs.add(POINTER).writePointer(NULL);
    cArgs.add(2 * POINTER).writePointer(argiArr);
    const lineBuf = Memory.alloc(4);
    lineBuf.writeS32(0);
    cArgs.add(3 * POINTER).writePointer(lineBuf);
    const ex1 = Memory.alloc(POINTER);
    ex1.writePointer(NULL);
    api.runtimeInvoke(ctorMethod, ds, cArgs, ex1);
    if (!ex1.readPointer().isNull()) throw new Error('创建延迟脚本对象失败');
    ds.add(dsWait).writeS32(0);
    prepared.push({ds, scriptText});
  }
  for (const item of prepared) {
    const aArgs = Memory.alloc(POINTER);
    aArgs.writePointer(item.ds);
    const ex = Memory.alloc(POINTER);
    ex.writePointer(NULL);
    api.runtimeInvoke(addMethod, dl, aArgs, ex);
    if (!ex.readPointer().isNull()) throw new Error('加入原生脚本队列失败');
  }
  const state = readMisc();
  state.nativeQueued = prepared.length;
  state.nativeSkipped = skipped;
  state.nativeTexts = prepared.map(item => item.scriptText);
  return state;
}

function readState() {
  const people = humans().map(readHuman);
  const itemData = readItems();
  return {
    resources: readResources(),
    students: people.filter(person => person.kind === 0),
    teachers: people.filter(person => person.kind === 1),
    highSpeedUnlocked: readHighSpeed(),
    lessonBoost: readLessonBoost(),
    skills: skillObjects().map(readSkill),
    items: itemData.items,
    itemMaximum: itemData.maximum
  };
}
rpc.exports = {readState, readResources, applyResources, applyHighSpeed, applyLessonBoost, restoreLessonBoost, applyHuman, applyStudentsFit, applyTeacherSkill, readItems, applyItems, readMisc, applyBuildingState, unlockBuildingsNative};
"""
IL2CPP_SCRIPT = (
    IL2CPP_SCRIPT.replace("__PARAM_MAX__", str(PARAM_MAX))
    .replace("__SUBJECT_MAX__", str(SUBJECT_MAX))
    .replace("__TEACHER_SUBJECT_MAX__", str(TEACHER_SUBJECT_MAX))
    .replace("__RESOURCE_MAX__", str(RESOURCE_MAX))
    .replace("__POINT_MAX__", str(POINT_MAX))
    .replace("__LESSON_BOOST_MAX__", str(LESSON_BOOST_MAX))
)


class IL2CPPGame:
    def __init__(self, backup_root=None):
        self.session = None
        self.script = None
        self.pid = None
        self.backup_created = False
        self.backup_root = validate_backup_root(backup_root or DEFAULT_BACKUP_ROOT)
        self._events = SimpleQueue()
        self._event_lock = Lock()
        self._session_token = 0

    def _on_message(self, token, message, _data):
        if message.get("type") == "error":
            detail = message.get("stack") or message.get("description") or str(message)
            self._events.put((token, {"type": "error", "message": str(detail)}))

    def _on_detached(self, token, reason, crash=None):
        detail = str(reason)
        if crash is not None:
            detail += f"：{crash}"
        self._events.put((token, {"type": "detached", "message": detail}))

    def drain_events(self):
        result = []
        while True:
            try:
                token, event = self._events.get_nowait()
            except Empty:
                break
            with self._event_lock:
                if token != self._session_token:
                    continue
                if event["type"] == "detached":
                    self._session_token += 1
                    self.script = None
                    self.session = None
                    self.pid = None
                    self.backup_created = False
                result.append(event)
        return result

    def connect(self):
        self.close()
        device = frida.get_local_device()
        process = next(
            (item for item in device.enumerate_processes() if item.name.lower() == GAME_NAME.lower()),
            None,
        )
        if process is None:
            raise RuntimeError("未找到 KairoGames.exe，请先启动游戏并载入存档")
        token = self._session_token
        session = device.attach(process.pid)
        with self._event_lock:
            self.session = session
            self.pid = process.pid
        try:
            session.on("detached", lambda reason, crash=None: self._on_detached(token, reason, crash))
            script = session.create_script(IL2CPP_SCRIPT)
            with self._event_lock:
                self.script = script
            script.on("message", lambda message, data: self._on_message(token, message, data))
            script.load()
        except Exception as exc:
            try:
                self.close()
            except Exception as cleanup_error:
                raise RuntimeError(f"连接失败：{exc}；清理失败：{cleanup_error}") from exc
            raise

    def _exports(self):
        if self.script is None or (self.session is not None and self.session.is_detached):
            raise RuntimeError("请先连接游戏")
        return self.script.exports_sync

    def ensure_backup(self):
        if self.backup_created:
            return
        source = game_saves()
        if source is None or not source.is_dir():
            raise RuntimeError("未找到游戏存档目录，备份保护未建立")
        target = self.backup_root / datetime.now().strftime("%Y%m%d-%H%M%S-%f") / "saves"
        target.parent.mkdir(parents=True, exist_ok=False)
        try:
            shutil.copytree(source, target)
        except Exception:
            shutil.rmtree(target.parent, ignore_errors=True)
            raise
        self.backup_created = True

    def _write(self, method, *args):
        self._exports()
        try:
            self.ensure_backup()
        except Exception as exc:
            raise RuntimeError(f"备份保护未建立，本次未写入：{exc}") from exc
        try:
            return getattr(self._exports(), method)(*args)
        except Exception as exc:
            raise RuntimeError(f"可能已部分写入，请先刷新确认，不要直接重复应用。原始错误：{exc}") from exc

    def read_state(self):
        for attempt in range(4):
            state = self._exports().read_state()
            named_objects = state["students"] + state["teachers"] + state["items"] + state["skills"]
            if all(item["name"] and "\ufffd" not in item["name"] for item in named_objects):
                break
            if attempt < 3:
                time.sleep(0.2)
        return state

    def read_resources(self):
        return self._exports().read_resources()

    def write_resources(self, values):
        return self._write("apply_resources", values)

    def set_high_speed_unlocked(self, unlocked):
        return self._write("apply_high_speed", bool(unlocked))

    def set_lesson_boost(self, value):
        return self._write("apply_lesson_boost", value)

    def update_student(self, student_id, category, params, subjects, attitude):
        return self._write("apply_human", {
            "id": student_id,
            "kind": 0,
            "category": category,
            "params": params,
            "subjects": subjects,
            "attitude": attitude,
        })

    def fit_students(self, student_ids):
        return self._write("apply_students_fit", {"ids": student_ids})

    def update_teacher(self, teacher_id, level, subjects):
        return self._write("apply_human", {
            "id": teacher_id,
            "kind": 1,
            "level": level,
            "subjects": subjects,
        })

    def update_teacher_skill(self, teacher_id, skill_id):
        return self._write("apply_teacher_skill", {
            "id": teacher_id,
            "skillId": skill_id,
        })

    def update_items(self, item_ids, value=None, safe_max=False):
        return self._write("apply_items", {
            "ids": item_ids,
            "value": value,
            "safeMax": safe_max,
        })

    def read_misc(self):
        for attempt in range(4):
            state = self._exports().read_misc()
            names = [item["name"] for item in state["buildings"]] + [item["name"] for item in state["trophies"]]
            if all(name and "\ufffd" not in name for name in names):
                break
            if attempt < 3:
                time.sleep(0.2)
        return state

    def set_buildings_unlocked(self, ids, unlocked):
        return self._write("apply_building_state", {"ids": list(ids), "unlocked": bool(unlocked)})

    def unlock_buildings_native(self, ids):
        return self._write("unlock_buildings_native", {"ids": list(ids)})

    def close(self):
        script = self.script
        session = self.session
        self.script = None
        self.session = None
        self.pid = None
        self.backup_created = False
        with self._event_lock:
            self._session_token += 1
        error = None
        if script is not None:
            try:
                script.exports_sync.restore_lesson_boost()
            except Exception as exc:
                error = exc
            try:
                script.unload()
            except Exception as exc:
                error = error or exc
        if session is not None:
            try:
                session.detach()
            except Exception as exc:
                error = error or exc
        if error is not None:
            raise RuntimeError(f"释放游戏连接失败：{error}")
