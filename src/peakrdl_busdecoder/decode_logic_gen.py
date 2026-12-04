from collections import deque
from enum import Enum

from systemrdl.node import AddressableNode, RegNode
from systemrdl.walker import WalkerAction

from .body import Body, ForLoopBody, IfBody
from .design_state import DesignState
from .listener import BusDecoderListener
from .sv_int import SVInt
from .utils import get_indexed_path

# Address ranges of siblings are disjoint, so decode chains can be split into independent chains.
MAX_DECODE_CHAIN = 128


class DecodeLogicFlavor(Enum):
    READ = "rd"
    WRITE = "wr"

    @property
    def cpuif_address(self) -> str:
        return f"cpuif_{self.value}_addr"

    @property
    def cpuif_select(self) -> str:
        return f"cpuif_{self.value}_sel"


class DecodeLogicGenerator(BusDecoderListener):
    def __init__(
        self,
        ds: DesignState,
        flavor: DecodeLogicFlavor,
    ) -> None:
        super().__init__(ds)
        self._flavor = flavor

        self._decode_stack: deque[Body] = deque()  # Tracks decoder body
        self._cond_stack: deque[str] = deque()  # Tracks conditions nested for loops

        # Initial Stack Conditions
        self._decode_stack.append(IfBody(max_chain=MAX_DECODE_CHAIN))

    def cpuif_addr_predicate(self, node: AddressableNode, total_size: bool = True) -> list[str]:
        # Generate address bounds
        addr_width = self._ds.addr_width + 1
        rel_addr = self._ds.node_base_address(node)
        l_bound = SVInt(
            rel_addr,
            addr_width,
        )
        if total_size:
            u_bound = l_bound + SVInt(node.total_size, addr_width)
        else:
            u_bound = l_bound + SVInt(node.size, addr_width)

        array_stack = list(self._array_stride_stack)
        if total_size and node.array_dimensions:
            array_stack = array_stack[: -len(node.array_dimensions)]

        # Handle arrayed components
        l_bound_comp = [str(l_bound)]
        u_bound_comp = [str(u_bound)]
        for i, stride in enumerate(array_stack):
            l_bound_comp.append(f"({addr_width}'(i{i})*{SVInt(stride, addr_width)})")
            u_bound_comp.append(f"({addr_width}'(i{i})*{SVInt(stride, addr_width)})")

        # The exclusive upper bound can equal 2**addr_width. Extend the input,
        # bounds, and array arithmetic so that endpoint cannot wrap to zero.
        address = f"{{1'b0, {self._flavor.cpuif_address}}}"
        if len(l_bound_comp) == 1:
            lower_expr = f"{address} >= {l_bound_comp[0]}"
            upper_expr = f"{address} < {u_bound_comp[0]}"
        else:
            lower_expr = f"{address} >= {addr_width}'({'+'.join(l_bound_comp)})"
            upper_expr = f"{address} < {addr_width}'({'+'.join(u_bound_comp)})"

        predicates: list[str] = []
        # Avoid redundant comparisons against the complete input address range.
        if not (l_bound.value == 0 and len(l_bound_comp) == 1):
            predicates.append(lower_expr)
        if not (u_bound.value == (1 << self._ds.addr_width) and len(u_bound_comp) == 1):
            predicates.append(upper_expr)

        if not predicates:
            # If there are no predicates, return a tautology to avoid generating empty conditions.
            predicates.append("1'b1")

        return predicates

    def cpuif_prot_predicate(self, node: AddressableNode) -> list[str]:
        if self._flavor == DecodeLogicFlavor.READ:
            # Can we have PROT on read? (axi full?)
            return []

        # TODO: Implement
        return []

    def _access_predicate(self, node: AddressableNode) -> list[str]:
        if not isinstance(node, RegNode):
            return []
        permitted = node.has_sw_readable if self._flavor == DecodeLogicFlavor.READ else node.has_sw_writable
        return [] if permitted else ["1'b0"]

    def enter_AddressableComponent(self, node: AddressableNode) -> WalkerAction | None:
        action = super().enter_AddressableComponent(node)
        should_decode = action == WalkerAction.SkipDescendants

        conditions: list[str] = []
        conditions.extend(self.cpuif_addr_predicate(node))
        conditions.extend(self.cpuif_prot_predicate(node))
        conditions.extend(self._access_predicate(node))
        condition = " && ".join(f"({c})" for c in conditions) if len(conditions) > 1 else conditions[0]

        # Generate condition string and manage stack
        if node.array_dimensions:
            # arrayed component with new if-body
            self._cond_stack.append(condition)
            base = self.loop_base_index(node)
            for i, dim in enumerate(node.array_dimensions, base):
                fb = ForLoopBody(
                    "int",
                    f"i{i}",
                    self._ds.resolve_loop_bound(node, i - base, dim),
                )
                self._decode_stack.append(fb)

            self._decode_stack.append(IfBody(max_chain=MAX_DECODE_CHAIN))
        elif should_decode and isinstance(self._decode_stack[-1], IfBody):
            # non-arrayed component with if-body
            ifb = self._decode_stack[-1]
            with ifb.cm(condition) as b:
                b += f"{self._flavor.cpuif_select}.{get_indexed_path(self._ds.top_node, node)} = 1'b1;"
                b += f"{self._flavor.cpuif_select}.cpuif_err = 1'b0;"
        return action

    def exit_AddressableComponent(self, node: AddressableNode) -> None:
        if not node.array_dimensions:
            # Scalar exits must unwind the same depth bookkeeping as arrays.
            super().exit_AddressableComponent(node)
            return

        ifb = self._decode_stack.pop()
        if not ifb:
            assert isinstance(ifb, IfBody), "Decode stack should only contain IfBody's in practice"
            conditions: list[str] = []
            conditions.extend(self.cpuif_addr_predicate(node, total_size=False))
            conditions.extend(self._access_predicate(node))
            condition = " && ".join(f"({c})" for c in conditions)
            with ifb.cm(condition) as b:
                b += f"{self._flavor.cpuif_select}.{get_indexed_path(self._ds.top_node, node)} = 1'b1;"
                b += f"{self._flavor.cpuif_select}.cpuif_err = 1'b0;"
        self._decode_stack[-1] += ifb
        for _ in node.array_dimensions:
            b = self._decode_stack.pop()
            if not b:
                continue

            if isinstance(self._decode_stack[-1], IfBody):
                ifb = self._decode_stack[-1]
                with ifb.cm(self._cond_stack.pop()) as parent_b:
                    parent_b += b
            else:
                self._decode_stack[-1] += b

        super().exit_AddressableComponent(node)

    def __str__(self) -> str:
        body = self._decode_stack[-1]

        if isinstance(body, IfBody):
            if len(body) == 0:
                return f"{self._flavor.cpuif_select}.cpuif_err = 1'b1;"
            elif len(body) == 1 and body._branches[0][0] == "1'b1":
                # Special case for single-branch decoders to avoid generating redundant if statements
                return str(body._branches[0][1])
            if not body.is_split:
                # Unmapped fallthrough; split chains rely on the error default set by the module
                with body.cm(...) as b:
                    b += f"{self._flavor.cpuif_select}.cpuif_err = 1'b1;"

        return str(body)
