# 98. Records: field defaults, static methods, and methods as values

Issue: #276

## Context

A record with many settings had to be built with every field, functions that
build a record in a special way stood outside of its class, and passing a method
as a callback took a lambda.

## Goals

- `name: T = expr` for fields
- Methods without `self`, called as `Class.f(...)`
- `x.m` as a function value

## Non-Goals

- Defaults that need the running program, such as `{}` or another record
- Calling a static method through a record, and `Class.m(x)` for a method
- Class variables, properties, inheritance; polymorphism is #104

## Rules

A default is a constant expression (spec 97), so it is the same immutable value for
every record. A `Dict` would raise the question whether records share it; a
static method that builds the record answers it in the program.

A method is static when its first parameter is not `self`. Calls go through the
class, also with a module in front. The two kinds share one set of names with
the fields.

`x.m` evaluates `x` and gives a function value with the remaining parameters. It
refers to the record, so it sees later changes and keeps the record alive. As
for all function values, defaults and keyword arguments do not apply.

## Implementation

A static method is the function `Class.f`, as a method is `Class.m` with `self`
first. `Class.f` as a value works like the name of a top-level function.

A method takes its record as a pointer in the first parameter, and the code of a
closure takes its environment the same way (spec 71). So the value `x.m` is the
pair of the method's code and the record, without a thunk or an allocation.
