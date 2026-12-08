/**
 * 校园网里仍有旧版浏览器（Chrome 64~80 / Safari 12~13）。
 * 构建目标已压到 es2017，语法能解析；这里补齐源码里用到的较新运行时 API，
 * 避免在老设备上出现 "xxx is not a function" 导致白屏。
 */

type AnyFunction = (...args: any[]) => any;

function defineMember(target: any, name: string, implementation: AnyFunction): void {
  if (typeof target[name] === "function") return;
  Object.defineProperty(target, name, {
    value: implementation,
    writable: true,
    configurable: true,
  });
}

// Array.prototype.at / String.prototype.at（ES2022，Chrome 92 / Safari 15.4）
defineMember(Array.prototype, "at", function at(this: any[], index: number) {
  const length = this.length >>> 0;
  let position = Math.trunc(Number(index)) || 0;
  if (position < 0) position += length;
  return position < 0 || position >= length ? undefined : this[position];
});

defineMember(String.prototype, "at", function at(this: string, index: number) {
  const text = String(this);
  let position = Math.trunc(Number(index)) || 0;
  if (position < 0) position += text.length;
  return position < 0 || position >= text.length ? undefined : text.charAt(position);
});

// Array.prototype.flat / flatMap（ES2019，Chrome 69 / Safari 12）
defineMember(Array.prototype, "flat", function flat(this: any[], depth?: number) {
  const level = depth === undefined ? 1 : Math.max(0, Math.trunc(Number(depth)) || 0);
  const flatten = (items: any[], remaining: number): any[] => {
    const result: any[] = [];
    for (const item of items) {
      if (Array.isArray(item) && remaining > 0) result.push(...flatten(item, remaining - 1));
      else result.push(item);
    }
    return result;
  };
  return flatten(this, level);
});

defineMember(Array.prototype, "flatMap", function flatMap(this: any[], callback: AnyFunction, thisArg?: unknown) {
  return (Array.prototype as any).flat.call(
    this.map((item: any, index: number) => callback.call(thisArg, item, index, this)),
    1,
  );
});

// globalThis（Chrome 71 / Safari 12.1）
if (typeof (window as any).globalThis === "undefined") {
  (window as any).globalThis = window;
}

// Object.hasOwn（ES2022，Chrome 93 / Safari 15.4）——recharts / d3 链路会用到
if (typeof (Object as any).hasOwn !== "function") {
  Object.defineProperty(Object, "hasOwn", {
    value: function hasOwn(target: object, property: PropertyKey): boolean {
      if (target === null || target === undefined) {
        throw new TypeError("Cannot convert undefined or null to object");
      }
      return Object.prototype.hasOwnProperty.call(Object(target), property);
    },
    writable: true,
    configurable: true,
  });
}

// Object.fromEntries（ES2019，Chrome 73 / Safari 12.1）
if (typeof (Object as any).fromEntries !== "function") {
  Object.defineProperty(Object, "fromEntries", {
    value: function fromEntries(entries: Iterable<readonly [PropertyKey, any]>): Record<PropertyKey, any> {
      const result: Record<PropertyKey, any> = {};
      for (const entry of entries) {
        if (!entry) throw new TypeError("Iterator value is not an entry object");
        result[entry[0] as any] = entry[1];
      }
      return result;
    },
    writable: true,
    configurable: true,
  });
}

// String.prototype.replaceAll（ES2021，Chrome 85 / Safari 13.1）
defineMember(String.prototype, "replaceAll", function replaceAll(
  this: string,
  search: string | RegExp,
  replacement: string,
) {
  if (search instanceof RegExp) {
    if (!search.global) throw new TypeError("replaceAll requires a global RegExp");
    return String(this).replace(search, replacement);
  }
  return String(this).split(String(search)).join(replacement);
});

// String.prototype.trimStart / trimEnd（ES2019，Chrome 66 / Safari 12）
defineMember(String.prototype, "trimStart", function trimStart(this: string) {
  return String(this).replace(/^\s+/, "");
});
defineMember(String.prototype, "trimEnd", function trimEnd(this: string) {
  return String(this).replace(/\s+$/, "");
});

// Promise.allSettled（ES2020，Chrome 76 / Safari 13）
if (typeof (Promise as any).allSettled !== "function") {
  (Promise as any).allSettled = function allSettled(items: Iterable<any>) {
    return Promise.all(
      Array.from(items).map((item) =>
        Promise.resolve(item).then(
          (value) => ({ status: "fulfilled", value }),
          (reason) => ({ status: "rejected", reason }),
        ),
      ),
    );
  };
}

// Promise.any（ES2021，Chrome 85 / Safari 14）
if (typeof (Promise as any).any !== "function") {
  (Promise as any).any = function any(items: Iterable<any>) {
    return new Promise((resolve, reject) => {
      const list = Array.from(items);
      let rejected = 0;
      const errors: any[] = [];
      if (!list.length) {
        const error = new Error("All promises were rejected");
        (error as any).name = "AggregateError";
        reject(error);
        return;
      }
      list.forEach((item, index) => {
        Promise.resolve(item).then(resolve, (reason) => {
          errors[index] = reason;
          rejected += 1;
          if (rejected === list.length) {
            const error = new Error("All promises were rejected");
            (error as any).name = "AggregateError";
            (error as any).errors = errors;
            reject(error);
          }
        });
      });
    });
  };
}

// Array.prototype.findLast / findLastIndex（ES2022，Chrome 97 / Safari 15.4）
defineMember(Array.prototype, "findLast", function findLast(this: any[], predicate: AnyFunction, thisArg?: unknown) {
  for (let index = this.length - 1; index >= 0; index -= 1) {
    if (predicate.call(thisArg, this[index], index, this)) return this[index];
  }
  return undefined;
});
defineMember(Array.prototype, "findLastIndex", function findLastIndex(
  this: any[],
  predicate: AnyFunction,
  thisArg?: unknown,
) {
  for (let index = this.length - 1; index >= 0; index -= 1) {
    if (predicate.call(thisArg, this[index], index, this)) return index;
  }
  return -1;
});

// queueMicrotask（Chrome 71 / Safari 12.1）
if (typeof (window as any).queueMicrotask !== "function") {
  (window as any).queueMicrotask = function queueMicrotask(callback: () => void) {
    Promise.resolve().then(callback);
  };
}

// structuredClone（Chrome 98 / Safari 15.4）——图表库内部做深拷贝时会直接调用
if (typeof (globalThis as any).structuredClone !== "function") {
  const cloneValue = (input: any, seen: WeakMap<object, any>): any => {
    if (input === null || typeof input !== "object") return input;
    if (seen.has(input)) return seen.get(input);
    if (input instanceof Date) return new Date(input.getTime());
    if (input instanceof RegExp) return new RegExp(input.source, input.flags);
    if (input instanceof ArrayBuffer) return input.slice(0);
    if (Array.isArray(input)) {
      const output: any[] = [];
      seen.set(input, output);
      input.forEach((item, index) => {
        output[index] = cloneValue(item, seen);
      });
      return output;
    }
    if (input instanceof Map) {
      const output = new Map();
      seen.set(input, output);
      input.forEach((value, key) => output.set(cloneValue(key, seen), cloneValue(value, seen)));
      return output;
    }
    if (input instanceof Set) {
      const output = new Set();
      seen.set(input, output);
      input.forEach((value) => output.add(cloneValue(value, seen)));
      return output;
    }
    const output = Object.create(Object.getPrototypeOf(input));
    seen.set(input, output);
    Object.keys(input).forEach((key) => {
      output[key] = cloneValue(input[key], seen);
    });
    return output;
  };
  (globalThis as any).structuredClone = function structuredClone(value: any) {
    return cloneValue(value, new WeakMap());
  };
}

export {};
