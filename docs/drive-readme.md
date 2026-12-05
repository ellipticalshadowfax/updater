# Read me: keeping this library up to date

This is the guide for the program on this drive, in English and in Spanish. Read it from the top the first time. Sections about what the program shows are word for word the same as the program's own Help button (a test checks that); the sections around them are extra step-by-step detail. Put this file next to the program on the drive.

Esta es la guía del programa de este disco, en inglés y en español. La versión en español empieza más abajo, en "# Español".

# English

## Starting the program

1. Plug the drive into the computer and open it in File Explorer.
2. In the top folder of the drive, double-click Launcher.exe. No administrator password is needed and no black window opens.
3. A window titled My Library opens. It shows the buttons Update online, Add from USB or folder, Make a pack for a friend, My library, Check my drive and Help, and the free space left on the drive.
4. The button at the top that says "Español" switches the program to Spanish. In Spanish it says "English" and switches back.
5. Keep the drive plugged in while the program works. If a screen says "Working... please do not unplug the drive", wait for it to finish.

If Windows shows a blue or white "protected your PC" box the first time, it is because the program is new to that computer. Read what it says; if you trust where the drive came from, choose "More info" and then "Run anyway".

## Connecting to the update server

Only Update online uses the internet. All other buttons work with no connection.

1. Press Update online. The program starts its own copy of Tor, which hides who is asking. It lives on the drive, not on the computer. You see "Connecting to the network" with a percentage that goes from 0 to 100%.
2. The first time, or on a slow connection, this can take a minute or two. Wait; you can press Cancel at any time and nothing is changed.
3. If the direct way is blocked (some schools, offices and countries block Tor), the program tries other ways by itself, one after the other, using bridges: Snowflake, then obfs4, then webtunnel. You do not have to type anything. Each try can take a minute or two, and the percentage starts again. Be patient.
4. If every way fails you see "No connection". Check that the computer is online and try again later. If it still fails, ask the person who gave you the drive for a newer update on a USB stick and use Add from USB or folder: a newer update can bring a fresh list of bridges.
5. Sometimes the main servers cannot be reached but there is a backup server on the ordinary internet. The window "The main update servers could not be reached" then says who can see what. Read it. Press Do not connect to stop, or Connect to go on. Closing the window counts as Do not connect.
6. Sometimes a window titled "A message for you" appears first, with a note from the publisher. Press Got it when you have read it, or Remind me later to see it again next time.

## Step by step: Update online

1. Press Update online and wait for the connection (see above). The screen says "Looking for new things...", and shows when the drive was last checked.
2. If a newer version of the program itself exists, a question appears before anything is downloaded. See "Updating the program itself" below. Answer it and the update goes on.
3. The window "Choose what to download" opens. At the top you can type in "Search by name" and use the "File type" list (the first choice is "All filetypes") to show one kind of file, for example EPUB. Clear empties the search.
4. Tick the boxes of the groups you want. Click the arrow, or press the Right arrow key, to open a group and tick single files. Space ticks or unticks the line you are on. The columns show Name, Size, "On this drive" (for example 12 of 40) and Status. Status is "On your drive", "Will download" or "You removed it".
5. Below the list, "Tick all found" and "Untick all found" act only on the files the search found. If a search finds too many, only the first ones are shown: type more to narrow it down.
6. Look at the bar under the list. It says "Chosen to download: ..." and the free space left. "There is enough room." means you can go on. "This will not fit. You need ... more free space." means you must untick something or press Free up space, and the Download button stays off until it fits.
7. Press Download now. Depending on the update, the screens "New editions of files you have" and "No longer offered" may come first (see "Changes in an update"). Decide on each, then press Continue.
8. Watch the progress: "Downloading... 12 of 40". You can leave it running. Cancel asks first, then stops; what already arrived is kept and the next try carries on from there.
9. At the end you see "All done." with what was added, replaced, moved or set aside. If the update moved files, the button Show what moved lists them.

Slow mode: before downloading you can choose Normal or "Slow (takes longer)". Slow mode asks for the files in random order with pauses, and shows "Waiting (slow mode)" with a countdown. See "What the server can see".

## Freeing up space

Free up space appears when there is not enough room. It also appears in My library.

1. Press Free up space. The list starts with the things you will miss least.
2. Tick what you are willing to remove. The text says how much more room you need and how much you selected, and tells you when "That is enough."
3. Confirm. The space is freed right away. Removed things can come back with a later update (they show as "Removed" in My library, and Restore brings them back at the next update).
4. Nothing is removed unless you tick it and confirm.

You can do the same by hand in My library: select a line and press Remove. A set that must stay whole says "This set can only be removed or restored as a whole."

## How the drive is updated

There are three ways to add things to this drive.

- Update online: the program asks the update server for its list, shows you what is new, and downloads only what you choose.
- Add from USB or folder: copies from a stick or from a friend's pack. Nothing goes over the internet.
- Make a pack for a friend: copies things from this drive for someone else.

Every update is checked before anything on your drive changes. If an update stops half way, the next one carries on from where it stopped. An update never erases anything: files you tick for deletion are moved to the _Removed folder.

## Choosing what to download

After Update online gets the list, you see everything the publisher offers, in groups. Tick what you want. Open a group to pick single files. "On this drive" shows how many you already have, such as 12 of 40.

Groups marked New were added by the publisher. They are never downloaded unless you tick them.

Use the search box to find a name, and the file type list to show only one kind of file, such as EPUB. The bar shows whether your choices fit in the free space, and Download stays off until they do.

Unticking never deletes anything. To remove things from the drive, use My library.

## Changes in an update

Before downloading, the program may show up to two lists. Afterwards it may show a third.

- New editions: files you have, where the publisher now has a different edition. They start ticked. Ticked files are replaced by the new edition. Unticked files keep the edition you have. A new edition whose row says "Replaces" and names an older file takes the place of that file, which has the same contents: when it is ticked, the older file is moved to the _Removed folder and the new one is put in its place. Unticked, the older file stays and nothing is downloaded for the new one.
- No longer offered: files on your drive that the publisher stopped listing. They start unticked, and all of them stay. Tick a file only if you want it deleted. After you confirm, ticked files are moved to the _Removed folder on this drive. They are not erased.
- Moved: files already on your drive that got new places in the library. They are moved by themselves and nothing is downloaded for them. When it is done, the program tells you how many moved and can show the list.

Each list has a search box and the buttons Tick all and Untick all. When you have searched, the buttons apply to the files found.

When an update replaces, moves or keeps files, it writes a report. Open it with the button Open the report on the All done screen. The report is the file WHAT CHANGED.txt in the _Removed folder, with the newest update at the top. You may delete the _Removed folder by hand to free space; nothing else needs it.

## Check my drive

Check my drive offers four ways to check.

- Quick: looks that every file is there and the right size. It takes seconds. It does not read the files, so it cannot prove they are undamaged.
- Sample: the quick check, plus 5% of the files, picked at random, are read in full. It can find damage, but a damaged file outside that part goes unnoticed, so it cannot prove the drive is undamaged.
- Full: reads every file. This is the only way to prove that every file is undamaged. A big library can take hours.
- Continue the full check: shown when an earlier full check left a record. It is a full check that skips the files already proved and not changed since (same size and date).

Nothing is changed unless you press Repair.

## What the server can see

The update server can see which files you ask for in a session, because the program has to ask for them by name. It cannot see who you are: the usual connection goes through Tor.

The risk is small but real. If someone took over a server and kept logs, they could see that a connection asked for a particular set of files, but never whose connection it was. A small hand-picked set of files stands out more than a request for everything.

Slow mode asks in random order with pauses, which makes the pattern harder to read.

A backup server on the ordinary internet is different. The program always asks you first and tells you what that server can see.

## Updating the program itself

The program is updated separately from your library. When Update online finds a newer version of the program, it asks you first and downloads nothing unless you say yes. Only an update that comes from the publisher and passes the program's checks is accepted.

The new version is put in place the next time the program starts, so the program offers to restart. If you choose Later, nothing is lost: the update is put in place the next time you open the program.

The old version is kept in the Launcher.previous folder until the new one has started properly twice. If the new version does not start, the old one is put back by itself and the program tells you. If the program will not start at all, run the Restore-Launcher file in the drive's top folder.

Your library and your files are never touched by a program update. If a message says the update was not accepted, check that the date and time of this computer are right. Nothing was changed.

## The privacy cost of choosing files

Choosing only a few files has a small price. The update server sees the list of names you ask for, so a short hand-picked list stands out more than "everything". It never sees who you are. If this worries you, tick more than you need, or use Slow mode, which hides the pattern better. Both cost more time or space, never safety of your files.

## Check my drive, step by step

1. Press Check my drive. A window lists the ways to check. Quick is chosen at the start.
2. Pick a way and read the sentence under it. Quick proves the files exist and have the right size. Sample reads about 5% of them and can find damage but cannot prove there is none. Full reads every file and is the only one that proves the drive is undamaged. Continue the full check appears only after a full check was stopped; it skips what was already proved.
3. Press Start checking. You see "Checking your files... 12 of 40". Cancel asks first. A full check remembers its work, so you can continue it later.
4. The result is either "Everything is fine" or "Problems found: ... damaged and ... missing". After a Quick or Sample check the result also says it does not prove that no file is damaged. That is normal.
5. If there are problems, press Repair and confirm. Damaged files are kept next to the originals with ".yours" added to their names, and are never deleted. The next update or pack brings back what was damaged or missing, so keep enough free space for it.

## If something goes wrong

Every message says "Nothing was changed" when that is so. In general: unplug the drive, plug it in again, and try again.

- No connection: the internet or Tor could not be reached. Check the connection, try later, or use an update from a USB stick.
- Online update is not ready yet, or Online update not set up: the drive lacks the online files (the access key, the connection program or the server address). Get the drive's online files again.
- The server did not answer properly: try later.
- Date problem: this computer's date or time is wrong, or the update is too old. Fix the clock and try again.
- Do not use this: the update is not genuine. Do not use that copy. Get another from someone you trust.
- Old update, or Program too old: get a newer update or a newer copy of the program.
- This is not an update, or Cannot use this update: parts are missing or damaged. Try another copy.
- Not enough space, or Drive is full: tick fewer files or press Free up space.
- Cannot write to the drive: the drive or its folder is locked or read-only. Check the drive's lock switch.
- Drive not found: the drive was unplugged. Plug it in again.
- Program files missing: the drive lacks files the program needs. Get a fresh copy of the program files.
- Something is in the way: one of your own files or folders sits where the update wants to put something. Move or rename it in the Library folder.
- Library damaged: run Check my drive, or ask for help.
- Stopped: you pressed Cancel. Start again whenever you like.

If the program will not open after a program update: open the top folder of the drive and double-click Restore-Launcher-<version>.bat (the file name has the version number). It puts the previous version back. The file is there only while the old version is still kept. If you cannot find it, the new version has already started well twice and the old version was discarded.

## Where things are on the drive

- Launcher.exe and the folders next to it (_internal and Tor): the program. Do not move them.
- Library: your books and files, in folders by group. Open it to read them with any program.
- Library\_Removed: files you chose to delete in an update. They are moved here, not erased. You can copy them back out.
- Library\.library: the program's own records, including its Tor files. Leave it alone.
- Launcher.staged and Launcher.previous: temporary, during a program update.
- Restore-Launcher-<version>.bat: the rescue file (see above).
- trust.json, online.json and ClientAuth: settings that let the drive check updates and reach the server. Do not delete or share them.

# Español

## Iniciar el programa

1. Conecte el disco al equipo y ábralo en el Explorador de archivos.
2. En la carpeta principal del disco, haga doble clic en Launcher.exe. No pide contraseña de administrador y no se abre ninguna ventana negra.
3. Se abre una ventana llamada Mi biblioteca. Muestra los botones Actualizar por internet, Agregar desde USB o carpeta, Hacer un paquete para un amigo, Mi biblioteca, Revisar mi disco y Ayuda, y el espacio libre que queda en el disco.
4. El botón de arriba que dice "English" cambia el programa a inglés. En inglés dice "Español" y vuelve al español.
5. Mantenga el disco conectado mientras el programa trabaja. Si una pantalla dice "Trabajando... no desconecte el disco", espere a que termine.

Si Windows muestra un cuadro de "protegió su PC" la primera vez, es porque el programa es nuevo en ese equipo. Lea lo que dice; si confía en quien le dio el disco, elija "Más información" y luego "Ejecutar de todas formas".

## Conectarse al servidor de actualizaciones

Solo Actualizar por internet usa internet. Los demás botones funcionan sin conexión.

1. Pulse Actualizar por internet. El programa inicia su propia copia de Tor, que oculta quién pide. Está en el disco, no en el equipo. Verá "Conectando a la red" con un porcentaje de 0 a 100%.
2. La primera vez, o con una conexión lenta, puede tardar uno o dos minutos. Espere; puede pulsar Cancelar cuando quiera y no se cambia nada.
3. Si el camino directo está bloqueado (algunas escuelas, oficinas y países bloquean Tor), el programa prueba solo otros caminos, uno tras otro, con puentes: Snowflake, luego obfs4, luego webtunnel. No tiene que escribir nada. Cada intento puede tardar uno o dos minutos y el porcentaje vuelve a empezar. Tenga paciencia.
4. Si todos los caminos fallan, verá "Sin conexión". Compruebe que el equipo tenga internet e inténtelo más tarde. Si sigue fallando, pida a quien le dio el disco una actualización más nueva en una memoria USB y use Agregar desde USB o carpeta: una actualización nueva puede traer una lista nueva de puentes.
5. A veces no se llega a los servidores principales pero hay un servidor de respaldo en internet normal. La ventana "No se pudo llegar a los servidores principales de actualización" dice entonces quién puede ver qué. Léala. Pulse No conectar para parar, o Conectar para seguir. Cerrar la ventana cuenta como No conectar.
6. A veces aparece primero una ventana "Un mensaje para usted" con una nota del editor. Pulse Entendido cuando la haya leído, o Recordármelo más tarde para verla la próxima vez.

## Paso a paso: Actualizar por internet

1. Pulse Actualizar por internet y espere la conexión (vea arriba). La pantalla dice "Buscando novedades..." y muestra cuándo se revisó el disco por última vez.
2. Si existe una versión más nueva del programa mismo, aparece una pregunta antes de descargar nada. Vea "Actualizar el programa mismo" más abajo. Respóndala y la actualización sigue.
3. Se abre la ventana "Elegir qué descargar". Arriba puede escribir en "Buscar por nombre" y usar la lista "Tipo de archivo" (la primera opción es "Todos los tipos") para ver un solo tipo de archivo, por ejemplo EPUB. Borrar vacía la búsqueda.
4. Marque las casillas de los grupos que quiera. Haga clic en la flecha, o pulse la flecha derecha, para abrir un grupo y marcar archivos sueltos. La barra espaciadora marca o desmarca la línea en que está. Las columnas muestran Nombre, Tamaño, "En este disco" (por ejemplo 12 de 40) y Estado. El estado es "En su disco", "Se descargará" o "Usted lo quitó".
5. Bajo la lista, "Marcar todo lo encontrado" y "Desmarcar lo encontrado" actúan solo sobre los archivos que halló la búsqueda. Si una búsqueda halla demasiados, solo se muestran los primeros: escriba más para acotar.
6. Mire la barra bajo la lista. Dice "Elegido para descargar: ..." y el espacio libre que queda. "Hay espacio suficiente." significa que puede seguir. "No cabe. Necesita ... más de espacio libre." significa que debe desmarcar algo o pulsar Liberar espacio, y el botón Descargar queda desactivado hasta que quepa.
7. Pulse Descargar ahora. Según la actualización, pueden aparecer antes las pantallas "Ediciones nuevas de archivos que tiene" y "Ya no se ofrecen" (vea "Cambios en una actualización"). Decida en cada una y pulse Continuar.
8. Mire el avance: "Descargando... 12 de 40". Puede dejarlo en marcha. Cancelar pregunta primero y luego detiene; lo que ya llegó se conserva y el siguiente intento continúa desde ahí.
9. Al final verá "Listo." con lo que se agregó, reemplazó, movió o apartó. Si la actualización movió archivos, el botón Ver qué se movió los muestra.

Modo lento: antes de descargar puede elegir Normal o "Lento (tarda más)". El modo lento pide los archivos en orden aleatorio y con pausas, y muestra "Esperando (modo lento)" con una cuenta atrás. Vea "Lo que puede ver el servidor".

## Liberar espacio

Liberar espacio aparece cuando no hay suficiente lugar. También aparece en Mi biblioteca.

1. Pulse Liberar espacio. La lista empieza por lo que menos echará de menos.
2. Marque lo que esté dispuesto a quitar. El texto dice cuánto espacio más necesita y cuánto ha elegido, y avisa cuando "Con eso basta."
3. Confirme. El espacio se libera de inmediato. Lo quitado puede volver con una actualización posterior (aparece como "Quitado" en Mi biblioteca, y Recuperar lo trae de vuelta en la próxima actualización).
4. No se quita nada a menos que usted lo marque y confirme.

Puede hacer lo mismo a mano en Mi biblioteca: elija una línea y pulse Quitar. Un conjunto que debe quedar entero dice "Este conjunto solo se puede quitar o recuperar completo."

## Cómo se actualiza el disco

Hay tres formas de agregar cosas a este disco.

- Actualizar por internet: el programa pide su lista al servidor de actualizaciones, le muestra qué hay de nuevo y descarga solo lo que usted elija.
- Agregar desde USB o carpeta: copia desde una memoria o desde el paquete de un amigo. No se usa internet.
- Hacer un paquete para un amigo: copia cosas de este disco para otra persona.

Cada actualización se comprueba antes de cambiar algo en su disco. Si una actualización se corta a la mitad, la siguiente continúa desde donde quedó. Una actualización nunca borra nada: los archivos que usted marque para quitar pasan a la carpeta _Removed.

## Elegir qué descargar

Cuando Actualizar por internet obtiene la lista, ve todo lo que ofrece el editor, en grupos. Marque lo que quiera. Abra un grupo para elegir archivos sueltos. "En este disco" muestra cuántos ya tiene, por ejemplo 12 de 40.

Los grupos marcados como Nuevo los agregó el editor. Nunca se descargan a menos que usted los marque.

Use el cuadro de búsqueda para encontrar un nombre, y la lista de tipos de archivo para ver solo un tipo, como EPUB. La barra muestra si lo que eligió cabe en el espacio libre, y Descargar queda desactivado hasta que quepa.

Desmarcar nunca borra nada. Para quitar cosas del disco, use Mi biblioteca.

## Cambios en una actualización

Antes de descargar, el programa puede mostrar hasta dos listas. Después puede mostrar una tercera.

- Ediciones nuevas: archivos que usted tiene y de los que el editor ahora tiene otra edición. Empiezan marcados. Los marcados se reemplazan por la edición nueva. Los desmarcados conservan la edición que tiene. Una edición nueva cuya fila dice «Reemplaza a» y nombra un archivo anterior ocupa el lugar de ese archivo, que tiene el mismo contenido: si queda marcada, el archivo anterior se mueve a la carpeta _Removed y la nueva queda en su lugar. Desmarcada, el archivo anterior se queda y no se descarga nada para la nueva.
- Ya no se ofrecen: archivos de su disco que el editor dejó de listar. Empiezan sin marcar y todos se quedan. Marque un archivo solo si quiere quitarlo. Cuando usted confirme, los marcados pasan a la carpeta _Removed de este disco. No se borran.
- Movidos: archivos que ya estaban en su disco y recibieron otro lugar en la biblioteca. Se mueven solos y no se descarga nada para ellos. Al terminar, el programa le dice cuántos se movieron y puede mostrar la lista.

Cada lista tiene un cuadro de búsqueda y los botones Marcar todo y Desmarcar todo. Si ha buscado, los botones se aplican a los archivos encontrados.

Cuando una actualización reemplaza, mueve o conserva archivos, escribe un informe. Ábralo con el botón Ver el informe en la pantalla Listo. El informe es el archivo WHAT CHANGED.txt de la carpeta _Removed, con la actualización más reciente arriba. Puede borrar la carpeta _Removed a mano para liberar espacio; nada más la necesita.

## Revisar mi disco

Revisar mi disco ofrece cuatro formas de revisar.

- Rápida: comprueba que cada archivo esté y tenga el tamaño correcto. Tarda segundos. No lee los archivos, así que no puede demostrar que estén sin daño.
- Por muestreo: la revisión rápida, y además se leen completos el 5% de los archivos, elegidos al azar. Puede encontrar daños, pero un archivo dañado fuera de esa parte pasa inadvertido, así que no puede demostrar que el disco esté sin daño.
- Completa: lee todos los archivos. Es la única forma de demostrar que ningún archivo está dañado. Una biblioteca grande puede tardar horas.
- Continuar la completa: aparece cuando una revisión completa anterior dejó un registro. Es una revisión completa que omite los archivos ya comprobados y sin cambios desde entonces (mismo tamaño y fecha).

No se cambia nada a menos que usted pulse Reparar.

## Lo que puede ver el servidor

El servidor de actualizaciones puede ver qué archivos pide usted en una sesión, porque el programa tiene que pedirlos por su nombre. No puede ver quién es usted: la conexión habitual pasa por Tor.

El riesgo es pequeño pero real. Si alguien se apoderara de un servidor y guardara registros, podría ver que una conexión pidió un conjunto concreto de archivos, pero nunca de quién era esa conexión. Un conjunto pequeño de archivos elegidos a mano destaca más que pedirlo todo.

El modo lento pide en orden aleatorio y con pausas, lo que hace más difícil leer el patrón.

Un servidor de respaldo en internet normal es distinto. El programa siempre le pregunta antes y le dice qué puede ver ese servidor.

## Actualizar el programa mismo

El programa se actualiza aparte de su biblioteca. Cuando Actualizar por internet encuentra una versión más nueva del programa, primero le pregunta y no descarga nada si usted no dice que sí. Solo se acepta una actualización que viene del editor y pasa las comprobaciones del programa.

La versión nueva se instala la próxima vez que se inicia el programa, así que el programa le ofrece reiniciar. Si elige Más tarde, no se pierde nada: la actualización se instala la próxima vez que abra el programa.

La versión anterior se conserva en la carpeta Launcher.previous hasta que la nueva haya iniciado bien dos veces. Si la versión nueva no inicia, la anterior se vuelve a poner sola y el programa se lo dice. Si el programa no inicia en absoluto, ejecute el archivo Restore-Launcher de la carpeta principal del disco.

Una actualización del programa nunca toca su biblioteca ni sus archivos. Si un mensaje dice que la actualización no se aceptó, compruebe que la fecha y la hora de este equipo sean correctas. No se cambió nada.

## El costo en privacidad de elegir archivos

Elegir pocos archivos tiene un precio pequeño. El servidor de actualizaciones ve la lista de nombres que usted pide, así que una lista corta elegida a mano destaca más que "todo". Nunca ve quién es usted. Si esto le preocupa, marque más de lo que necesita o use el modo lento, que oculta mejor el patrón. Ambas cosas cuestan más tiempo o espacio, nunca la seguridad de sus archivos.

## Revisar mi disco, paso a paso

1. Pulse Revisar mi disco. Una ventana muestra las formas de revisar. Al empezar está elegida Rápida.
2. Elija una forma y lea la frase de abajo. Rápida demuestra que los archivos existen y tienen el tamaño correcto. Por muestreo lee cerca del 5% y puede encontrar daños, pero no demuestra que no haya. Completa lee todos los archivos y es la única que demuestra que el disco está sin daño. Continuar la completa aparece solo después de que se detuvo una revisión completa; omite lo ya comprobado.
3. Pulse Empezar a revisar. Verá "Revisando sus archivos... 12 de 40". Cancelar pregunta primero. Una revisión completa recuerda su trabajo, así que puede continuarla después.
4. El resultado es "Todo está bien" o "Se encontraron problemas: ... dañados y ... faltantes". Tras una revisión Rápida o Por muestreo, el resultado además dice que no demuestra que ningún archivo esté dañado. Es normal.
5. Si hay problemas, pulse Reparar y confirme. Los archivos dañados se guardan junto a los originales con ".yours" añadido al nombre y nunca se borran. La próxima actualización o paquete trae de vuelta lo dañado o faltante, así que deje espacio libre suficiente.

## Si algo sale mal

Cada mensaje dice "No se cambió nada" cuando es así. En general: desconecte el disco, vuelva a conectarlo e inténtelo de nuevo.

- Sin conexión: no se pudo llegar a internet o a Tor. Compruebe la conexión, inténtelo más tarde o use una actualización de una memoria USB.
- La actualización por internet todavía no está lista, o Actualización por internet sin configurar: al disco le faltan los archivos en línea (la llave de acceso, el programa de conexión o la dirección del servidor). Consiga de nuevo los archivos en línea del disco.
- El servidor no respondió bien: inténtelo más tarde.
- Problema con la fecha: la fecha o la hora de este equipo está mal, o la actualización es demasiado vieja. Corrija el reloj e inténtelo de nuevo.
- No use esto: la actualización no es genuina. No use esa copia. Consiga otra de alguien de confianza.
- Actualización antigua, o Programa demasiado antiguo: consiga una actualización más nueva o una copia más nueva del programa.
- Esto no es una actualización, o No se puede usar esta actualización: faltan partes o están dañadas. Pruebe otra copia.
- No hay espacio suficiente, o El disco está lleno: marque menos archivos o pulse Liberar espacio.
- No se puede escribir en el disco: el disco o su carpeta está bloqueado o es de solo lectura. Revise el interruptor de bloqueo del disco.
- No se encuentra el disco: se desconectó el disco. Vuelva a conectarlo.
- Faltan archivos del programa: al disco le faltan archivos que el programa necesita. Consiga una copia nueva de los archivos del programa.
- Hay algo en el camino: un archivo o carpeta suyo está donde la actualización quiere poner algo. Muévalo o cámbiele el nombre en la carpeta Library.
- Biblioteca dañada: ejecute Revisar mi disco o pida ayuda.
- Detenido: usted pulsó Cancelar. Empiece de nuevo cuando quiera.

Si el programa no abre después de una actualización del programa: abra la carpeta principal del disco y haga doble clic en Restore-Launcher-<versión>.bat (el nombre del archivo lleva el número de versión). Vuelve a poner la versión anterior. El archivo solo está mientras se conserva la versión anterior. Si no lo encuentra, la versión nueva ya inició bien dos veces y la anterior se descartó.

## Dónde está cada cosa en el disco

- Launcher.exe y las carpetas junto a él (_internal y Tor): el programa. No las mueva.
- Library: sus libros y archivos, en carpetas por grupo. Ábrala para leerlos con cualquier programa.
- Library\_Removed: archivos que usted eligió quitar en una actualización. Se mueven aquí, no se borran. Puede copiarlos de vuelta.
- Library\.library: los registros propios del programa, incluidos sus archivos de Tor. No la toque.
- Launcher.staged y Launcher.previous: temporales, durante una actualización del programa.
- Restore-Launcher-<versión>.bat: el archivo de rescate (vea arriba).
- trust.json, online.json y ClientAuth: ajustes que permiten al disco comprobar las actualizaciones y llegar al servidor. No los borre ni los comparta.
