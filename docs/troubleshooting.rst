Troubleshooting
===============

This page lists the warnings and errors that PeakRDL-BusDecoder users hit most
often, what each one means, and how to fix it. Messages quote the SystemRDL
source location (``file:line:col``) of the component involved, so start there.

.. contents::
    :local:
    :depth: 1


Unable to infer the CPU-interface data width
--------------------------------------------

.. code-block:: text

    top.rdl:2:13: warning: Unable to infer the CPU-interface data width of 'top': it has
    no registers of its own. Using 32 bits; set --data-width (data_width in the exporter
    API) to override.
    addrmap top { external m a @0; external m b @0x100; };
                ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
    top.rdl:2:26: info: 'a' is external, so it is not inspected
    addrmap top { external m a @0; external m b @0x100; };
                             ^

**Meaning.** The data width of every decoder interface is the widest
``accesswidth`` of any register in the exported addrmap, at any depth (nested
regfiles and addrmaps count) that is not under an ``external`` component.
Anything under an ``external`` component is deliberately *not* inspected, because
that logic lives in another block. Most decoders only contain external targets, so
there is nothing to infer from and the tool falls back to 32 bits.

**Fix.** Set the width your child blocks actually use:

.. code-block:: bash

    peakrdl busdecoder top.rdl -o out/ --data-width 64

or ``data_width = 64`` under ``[busdecoder]`` in ``peakrdl.toml``, or
``data_width=64`` in the Python API. A 32-bit fallback that matches your targets is
fine; the warning only asks you to confirm it. See :doc:`configuring`.


--data-width must be a power of two of at least 8 bits
------------------------------------------------------

The value is not one of 8, 16, 32, 64, 128, ... Choose a valid width or omit
the option to infer it.


--data-width N is smaller than register '...'
---------------------------------------------

An internal register has an ``accesswidth`` wider than the width you forced. The
message names the register and its source line. Raise ``--data-width`` to the
width it reports, or lower that register's ``accesswidth``. If the value comes
from a TOML file the message names the file and key, and passing ``--data-width``
on the command line overrides it.


Unaligned address offset / Unaligned array stride
-------------------------------------------------

.. code-block:: text

    error: Unaligned address offset 4 bytes for 'top.blk'; it must be a multiple of 8
    bytes, the 64-bit data width (set by --data-width). Move the component ...

Every addressable component must start on a multiple of the data width in bytes,
and array strides must be multiples of it too. The message states which width was
used and why. Either move the component (``@ 0x...``) or change its array stride
(``+= ...``), or reduce ``--data-width`` if the wide width was your own choice.


Multi-word register '...' has accesswidth N
-------------------------------------------

A register wider than its ``accesswidth`` (``regwidth`` > ``accesswidth``) is read
in several bus words. This decoder requires that ``accesswidth`` equal the bus
data width. Set ``accesswidth`` on that register to the width the message gives,
or change ``--data-width`` if you set it yourself and the other registers allow.


The 'sharedextbus' property is not supported
--------------------------------------------

The message names the addrmap or regfile that enables ``sharedextbus``. Remove the
property; each external target gets its own interface.


Property '...' references '...', which is not internal
------------------------------------------------------

A property such as ``resetsignal`` or a reference assignment points across the
boundary of an ``external`` component or outside the exported addrmap. Make the
target part of the exported addrmap, or remove the assignment. Exporting a common
ancestor that contains both components also works.


Instances '...' and '...' both resolve to master port name '...'
----------------------------------------------------------------

Two decode targets produce the same port name even after path qualification
(typically ``target[0]`` unrolled next to a literal ``target_0``). Rename one
instance, or lower ``--max-decode-depth`` so the decode boundary stops above them.


--addr-width N is too small
---------------------------

The address width must cover the whole map and at least one useful address bit.
The message gives the minimum. Use that value or larger, or omit ``--addr-width``.


cpuif_reset signal ... does not configure the built-in adapter
---------------------------------------------------------------

Warning only. The built-in CPU interfaces use fixed reset ports (named in the
message) and ignore the polarity or type you declared. Connect that port with the
polarity the message states.


Option conflicts (--clk-src, --apb-buffer)
------------------------------------------

Each message names the two options in conflict and a fix. Common cases:

* ``--clk-src off`` is rejected for AHB-Lite and AXI4-Lite because they need a
  clock and reset. Omit it or use ``design``/``cpuif``.
* ``--apb-buffer`` needs ``--clk-src design`` and an APB CPU interface.


AHB-Lite alignment errors
-------------------------

AHB-Lite targets must start on a 1 KiB boundary, be a multiple of 1 KiB in size,
and the data width must be a power of two from 32 to 1024. Place small register
maps inside an explicitly sized downstream block, and choose ``--data-width``
accordingly.


Unable to export due to previous errors
---------------------------------------

This is the summary line printed after one or more ``error:`` messages. Fix the
earlier messages first; this one carries no extra information.

Still stuck? Re-run with ``--debug`` for a full traceback and open an issue at
https://github.com/arnavsacheti/PeakRDL-BusDecoder/issues including the message
and the RDL snippet it points to.
