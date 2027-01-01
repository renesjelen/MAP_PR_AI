"""Bounded source-only dependency witnesses for a narrow Python/FastAPI path.

No evaluation of project code. No assertion about runtime, SQL execution, or test
results. Unknown constructs end a symbolic path instead of manufacturing edges.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass
import re

from .brief import stamp
from .explore import graph_revision
from .task_tools import _checked, digest
from .behavior import name
from .structured_claim import build_claim, verify_claim

MAX_STEPS=256
MAX_PATHS=32
MAX_CALL_DEPTH=4
MAX_EFFECTS=64
MAX_SOURCE_BYTES=4*1024*1024
MAX_WITNESSES=48
DEFS=(ast.FunctionDef,ast.AsyncFunctionDef)


@dataclass(frozen=True)
class Value:
    steps: tuple=()
    carrier: str | None=None
    unknown: bool=False
    carrier_steps: tuple=()


UNKNOWN=Value(unknown=True)
EMPTY=Value()


@dataclass
class Outcome:
    status: str
    env: dict
    value: Value=EMPTY
    guards: tuple=()


class Flow:
    def __init__(self,g,field):
        self.g,self.field=g,field
        self.texts={}
        self.digests={}
        self.trees={}
        self.total_bytes=0
        self.steps=0
        self.paths=1
        self.effects=[]
        self.gaps=[]
        self.bounded=False

    def anchor(self,path,node,kind,**extra):
        return dict(path=path,line=node.lineno,utf8_range=[node.lineno-1,node.col_offset,
            node.end_lineno-1,node.end_col_offset],file_text_digest=self.digests[path],
            kind=kind,**extra)

    def issue(self,path,node,reason):
        if len(self.gaps)<MAX_EFFECTS:
            row=self.anchor(path,node,"gap",reason=reason)
            if row not in self.gaps:self.gaps.append(row)
        else:
            self.bounded=True
        return UNKNOWN

    def step(self,path,node,kind,values,**extra):
        # Only selected-input data flows are recorded, not names that happen to match.
        if any(v.unknown or v.carrier for v in values):
            return self.issue(path,node,"unknown_expression_input")
        prev={}
        for value in values:
            for witness in value.steps:
                prev[witness["id"]]=witness
        if not prev:return EMPTY
        if len(prev)>=MAX_WITNESSES:
            self.bounded=True
            return self.issue(path,node,"witness_budget")
        row=self.anchor(path,node,kind,**extra)
        row["parents"]=[v.steps[-1]["id"] for v in values if v.steps]
        row["id"]=stamp([row,self.field])
        prev[row["id"]]=row
        return Value(tuple(prev.values()))

    def origin(self,path,node,kind,**extra):
        row=self.anchor(path,node,kind,**extra)
        row["parents"]=[]
        row["id"]=stamp([row,self.field])
        return Value((row,))

    def carrier_link(self,path,node,val,kind,**extra):
        if len(val.carrier_steps)>=MAX_WITNESSES:
            self.bounded=True
            return self.issue(path,node,"carrier_witness_budget")
        row=self.anchor(path,node,kind,**extra)
        row["parents"]=[val.carrier_steps[-1]["id"]] if val.carrier_steps else []
        row["id"]=stamp([row,self.field])
        return Value(carrier=val.carrier,carrier_steps=val.carrier_steps+(row,))

    def function(self,path,qualname,entry=False):
        if path not in self.texts:
            text=_checked(self.g,path)
            self.total_bytes+=len(text.encode("utf8"))
            if self.total_bytes>MAX_SOURCE_BYTES:raise ValueError("dataflow source read budget")
            self.texts[path]=text
            self.digests[path]=digest(text)
            self.trees[path]=ast.parse(text)
        tree=self.trees[path]
        candidates=[n for n in tree.body if isinstance(n,DEFS) and n.name==qualname]
        symbol=self.g.nodes.get("sym:"+path+"::"+qualname,{})
        if len(candidates)!=1 or not symbol:
            raise ValueError("Dataflow requires one visible top-level function")
        fn=candidates[0]
        first=min([fn.lineno]+[d.lineno for d in fn.decorator_list])
        if [first,fn.end_lineno]!=[symbol.get("line"),symbol.get("end_line")]:
            raise ValueError("Dataflow declaration differs from indexed source")
        if (fn.decorator_list and not entry) or fn.args.vararg or fn.args.kwarg or fn.args.kwonlyargs:
            raise ValueError("Unsupported callable declaration")
        return fn

    def expr(self,path,node,env,guards,stack):
        if node is None:return EMPTY
        self.steps+=1
        if self.steps>MAX_STEPS:
            self.bounded=True
            return self.issue(path,node,"step_budget")
        if isinstance(node,ast.Constant):return EMPTY
        if isinstance(node,ast.Name):return env.get(node.id,UNKNOWN)
        if isinstance(node,ast.Attribute):
            val=self.expr(path,node.value,env,guards,stack)
            if val.carrier:
                field=val.carrier+"."+node.attr
                if field==self.field:
                    link=self.carrier_link(path,node,val,"input_field",field=field)
                    return UNKNOWN if link.unknown else Value(link.carrier_steps)
                if self.field.startswith(field+"."):
                    link=self.carrier_link(path,node,val,"field_prefix",field=field)
                    return UNKNOWN if link.unknown else Value(carrier=field,carrier_steps=link.carrier_steps)
                return EMPTY
            # A property or descriptor on an arbitrary transformed object is unknown.
            if val.steps:return self.issue(path,node,"dynamic_attribute")
            return UNKNOWN if val.unknown else EMPTY
        if isinstance(node,ast.BinOp) and isinstance(node.op,(ast.Add,ast.Sub,ast.Mult,ast.Div,ast.FloorDiv,ast.Mod)):
            a=self.expr(path,node.left,env,guards,stack)
            b=self.expr(path,node.right,env,guards,stack)
            return self.step(path,node,"value_transform",[a,b],operation=type(node.op).__name__)
        if isinstance(node,(ast.Tuple,ast.List)):
            values=[self.expr(path,x,env,guards,stack) for x in node.elts]
            return self.step(path,node,"value_pack",values)
        if isinstance(node,ast.UnaryOp) and isinstance(node.op,(ast.Not,ast.UAdd,ast.USub)):
            return self.step(path,node,"value_transform",[self.expr(path,node.operand,env,guards,stack)],
                             operation=type(node.op).__name__)
        if isinstance(node,ast.Compare) and all(isinstance(op,(ast.Eq,ast.NotEq,ast.Gt,ast.GtE,ast.Lt,ast.LtE,ast.Is,ast.IsNot)) for op in node.ops):
            values=[self.expr(path,x,env,guards,stack) for x in [node.left,*node.comparators]]
            return self.step(path,node,"condition_value",values,operations=[type(x).__name__ for x in node.ops])
        if isinstance(node,ast.Await) and isinstance(node.value,ast.Call):
            return self.call(path,node.value,env,guards,stack,awaited=True)
        if isinstance(node,ast.Call):
            return self.call(path,node,env,guards,stack)
        return self.issue(path,node,"unsupported_expression")

    def call(self,path,node,env,guards,stack,awaited=False):
        from .processes import operation
        spelling=name(node.func)
        if not spelling:return self.issue(path,node,"dynamic_call_target")
        effect=operation(node)
        if effect:
            kind,callee,target=effect
            # Literal SQL statement and simple supplied parameter expressions:
            # never claim a dynamic SQL expression or inferred ORM field as known.
            if kind in ("insert","update","delete") and node.args and isinstance(node.args[0],ast.Constant) and isinstance(node.args[0].value,str) and target:
                values=[self.expr(path,a,env,guards,stack) for a in node.args[1:]]
                values += [self.expr(path,a.value,env,guards,stack) for a in node.keywords]
                data=self.step(path,node,"write_argument",values,operation=kind,resource=target)
            elif kind in ("commit","rollback","begin"):
                data=EMPTY
            else:
                data=UNKNOWN
                self.issue(path,node,"effect_argument_binding_unproven")
            return self.record_effect(path,node,kind,callee,target,data,guards)
        if len(stack)>=MAX_CALL_DEPTH:
            self.bounded=True
            return self.issue(path,node,"call_depth_limit")
        if any(isinstance(n,ast.Starred) for n in node.args) or any(k.arg is None for k in node.keywords):
            return self.issue(path,node,"dynamic_arguments")
        try:
            claim=build_claim(self.g,path,node.lineno,spelling)
            if claim["status"]!="verified":raise ValueError
            claim=verify_claim(self.g,claim)
            target=claim["to"]
            dest=target["symbol_id"]
            if dest in stack: 
                self.bounded=True
                return self.issue(path,node,"recursive_call")
            callee_path,qual=dest[4:].split("::",1)
            fn=self.function(callee_path,qual)
        except (ValueError,KeyError,SyntaxError,OSError):
            return self.issue(path,node,"unproven_call_target")
        if isinstance(fn,ast.AsyncFunctionDef)!=awaited:
            return self.issue(path,node,"async_call_without_matching_await")
        params=[*fn.args.posonlyargs,*fn.args.args]
        if len(node.args)>len(params):return self.issue(path,node,"argument_count")
        bound={p.arg:self.expr(path,a,env,guards,stack) for p,a in zip(params,node.args)}
        for k in node.keywords:
            if k.arg in bound or k.arg not in {p.arg for p in fn.args.args}:
                return self.issue(path,node,"argument_binding")
            bound[k.arg]=self.expr(path,k.value,env,guards,stack)
        if set(bound)!={p.arg for p in params}:
            return self.issue(path,node,"default_or_missing_argument")
        if any(v.unknown for v in bound.values()):
            return self.issue(path,node,"unknown_call_argument")
        if any(v.carrier for v in bound.values()):
            return self.issue(path,node,"whole_object_field_transfer_unproven")
        for p in params:
            val=bound[p.arg]
            if val.steps:
                moved=self.step(path,node,"argument_binding",[val],parameter=p.arg,target_symbol=dest,
                                claim_id=claim["claim_id"])
                bound[p.arg]=self.step(callee_path,p,"callee_parameter",[moved],parameter=p.arg)
            # If a whole carrier is passed through, its field still has the
            # original identity; record field extraction in that callee.
        outcomes=self.block(callee_path,fn.body,bound,guards,stack+(dest,))
        if any(o.status in ("unknown","raise") for o in outcomes):
            return self.issue(path,node,"callee_path_unproven_or_raises")
        returns=[o.value for o in outcomes]
        if len(returns)==1:return returns[0]
        if returns and all(v==EMPTY for v in returns) and not any(
                any(guard["depends_on_input"] for guard in o.guards[len(guards):]) for o in outcomes):
            return EMPTY
        return self.issue(path,node,"multiple_or_unknown_return_paths")

    def record_effect(self,path,node,kind,callee,target,data,guards):
        if len(self.effects)>=MAX_EFFECTS:
            self.bounded=True
            return self.issue(path,node,"effect_budget")
        control=any(g["depends_on_input"] for g in guards)
        relation=("unknown" if data.unknown else "data_and_control" if data.steps and control
                  else "data" if data.steps else "control_only" if control else "no_selected_input_dependency")
        self.effects.append(self.anchor(path,node,"effect",effect=kind,callee=callee,resource=target,
            relation=relation, data_steps=list(data.steps),guards=guards,
            basis="static_call_pattern_not_runtime_effect",execution_verified=False))
        return EMPTY if not data.unknown else UNKNOWN

    def block(self,path,body,env,guards,stack):
        """Enumerate bounded syntactic branch paths and refuse uncertain joins."""
        if not body:return [Outcome("normal",env,guards=tuple(guards))]
        node=body[0];rest=body[1:]
        def unknown(reason):
            return [Outcome("unknown",env,self.issue(path,node,reason),tuple(guards))]
        self.steps+=1
        if self.steps>MAX_STEPS:
            self.bounded=True
            return unknown("step_budget")
        if isinstance(node,ast.If):
            control=self.expr(path,node.test,env,guards,stack)
            if control.unknown:return unknown("unproven_branch_condition")
            choices=[(True,node.body),(False,node.orelse)]
            if isinstance(node.test,ast.Constant) and type(node.test.value) is bool:
                choices=[choices[0] if node.test.value else choices[1]]
            if self.paths+len(choices)-1>MAX_PATHS:
                self.bounded=True
                return unknown("branch_budget")
            self.paths+=len(choices)-1
            outcomes=[]
            for truth,branch in choices:
                guard=self.anchor(path,node.test,"condition",branch=truth,
                                  depends_on_input=bool(control.steps),data_steps=list(control.steps))
                outcomes.extend(self.block(path,branch,dict(env),guards+[guard],stack))
            normal=[o for o in outcomes if o.status=="normal"]
            terminal=[o for o in outcomes if o.status!="normal"]
            if not rest or not normal:return outcomes
            if any(o.status=="unknown" for o in terminal):
                return terminal+unknown("branch_join_unknown")
            if len(normal)==len(outcomes):
                # If both branches reach the join there is no control dependence
                # merely because a statement follows an if. Do not lose implicit
                # value selection across branches: refuse any divergent live slot.
                used={n.id for stmt in rest for n in ast.walk(stmt)
                      if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Load)}
                # Even equal abstract EMPTY values may be different constants
                # selected by the input. Without a phi/value proof, stop rather
                # than claiming independence after the join.
                assigned={n.id for stmt in [*node.body,*node.orelse] for n in ast.walk(stmt)
                          if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Store)}
                if control.steps and len(choices)>1 and used & assigned:
                    return unknown("branch_join_implicit_value_selection")
                keys=set().union(*(o.env.keys() for o in normal))
                merged={}
                for k in keys:
                    vals=[o.env.get(k,UNKNOWN) for o in normal]
                    if any(v!=vals[0] for v in vals[1:]):
                        if k in used:return unknown("branch_join_live_value")
                    else:merged[k]=vals[0]
                return self.block(path,rest,merged,guards,stack)
            # Other arms explicitly return or raise; only surviving branch
            # reaches rest, so its condition is relevant to subsequent effects.
            for o in normal:
                terminal.extend(self.block(path,rest,o.env,list(o.guards),stack))
            return terminal
        if isinstance(node,(ast.Assign,ast.AnnAssign)):
            targets=node.targets if isinstance(node,ast.Assign) else [node.target]
            if len(targets)!=1 or not isinstance(targets[0],ast.Name) or node.value is None:
                return unknown("unsupported_assignment")
            val=self.expr(path,node.value,env,guards,stack)
            if val.unknown:return unknown("assignment_flow_unknown")
            if val.steps:val=self.step(path,node,"assignment",[val],variable=targets[0].id)
            elif val.carrier:val=self.carrier_link(path,node,val,"container_alias",variable=targets[0].id)
            if val.unknown:return unknown("assignment_witness_limit")
            env=dict(env,**{targets[0].id:val})
        elif isinstance(node,ast.Expr):
            val=self.expr(path,node.value,env,guards,stack)
            if val.unknown:return [Outcome("unknown",env,val,tuple(guards))]
        elif isinstance(node,ast.Return):
            val=self.expr(path,node.value,env,guards,stack)
            return [Outcome("unknown" if val.unknown else "return",env,val,tuple(guards))]
        elif isinstance(node,ast.Raise):
            return [Outcome("raise",env,guards=tuple(guards))]
        elif isinstance(node,ast.Pass):
            pass
        else:
            return unknown("unsupported_statement")
        return self.block(path,rest,env,guards,stack)


def read(g,args):
    from .processes import select
    from .knowledge_tools import page
    from .scope import authority
    if authority(g.root) is not None:
        raise ValueError("Dataflow proof is not enabled for active scoped workflow")
    field=args.get("field")
    query=args.get("query","")
    if not isinstance(field,str) or not re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*){0,3}",field):
        raise ValueError("dataflow requires field: exact input parameter or dotted attribute")
    if not isinstance(query,str) or not re.fullmatch(r"[A-Za-z]+ /[^\r\n]*",query):
        raise ValueError("dataflow requires exact HTTP method and path")
    revision=graph_revision(g,check_disk=True)
    pairs=list(select(g.data,query))
    if len(pairs)!=1 or pairs[0][0].get("local_declaration"):
        raise ValueError("dataflow requires one visible non-closure route")
    route,_=pairs[0]
    flow=Flow(g,field)
    path,handler=route["path"],route["handler"]
    fn=flow.function(path,handler,entry=True)
    method,_,route_path=route["endpoint"].partition(" ")
    direct=[d for d in fn.decorator_list if isinstance(d,ast.Call)
            and isinstance(d.func,ast.Attribute) and d.func.attr==method.lower()
            and d.args and isinstance(d.args[0],ast.Constant) and d.args[0].value==route_path]
    if len(direct)!=1:
        raise ValueError("dataflow requires one direct literal route decorator; prefixes or dynamic routes unsupported")
    params=[*fn.args.posonlyargs,*fn.args.args]
    root=field.split(".")[0]
    if root not in {p.arg for p in params}:
        raise ValueError("dataflow field must start at a declared handler parameter")
    env={}
    for p in params:
        if p.arg!=root:env[p.arg]=EMPTY
        elif field==root:env[p.arg]=flow.origin(path,p,"input_parameter",field=field)
        else:env[p.arg]=Value(carrier=root,carrier_steps=flow.origin(path,p,"input_container_parameter",field=field).steps)
    flow.block(path,fn.body,env,[],("sym:"+path+"::"+handler,))
    if graph_revision(g,check_disk=True)!=revision:
        raise ValueError("dataflow snapshot changed")
    rows=flow.effects+flow.gaps
    return dict(page(rows,dict({"limit":10},**args)),mode="dataflow",source="index",routes=1,
        endpoint=route["endpoint"],field=field,graph_revision=revision,static_only=True,runtime_verified=False,
        tests_executed=False,partial=bool(flow.gaps or flow.bounded),effects=len(flow.effects),gaps=len(flow.gaps),
        bounds={"steps":flow.steps,"paths":flow.paths,"source_bytes":flow.total_bytes,"bounded":flow.bounded},
        limitation="Restricted static data/control-flow witnesses, not execution; unknown syntax stops a path.")
